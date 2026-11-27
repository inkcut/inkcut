# -*- coding: utf-8 -*-
"""
Created on Jul 25, 2015

Thanks to Lex Wernars

@author: jrm
@author: lwernars
"""
import asyncio

from atom.api import Bool, Bytes, Float, Instance, Int, Str, Value
from inkcut.core.api import Model, log
from inkcut.device.plugin import DeviceProtocol

#: Asks for the machine's state, which it answers at once: 0 ready,
#: 1 busy, 2 ready without media, 3 paused.
STATE = "\x1b\x05"


class GPGLConfig(Model):
    #: End each command with ETX (0x03) instead of starting it with one,
    #: as Silhouette Studio does. Machines like the Cameo 4 do not run a
    #: command until it is terminated. The commands typed in the device
    #: settings then take one command per line.
    append_etx = Bool().tag(config=True)

    #: Send jobs the way Silhouette Studio does: commands packed into
    #: writes of up to 180 bytes, each sent as soon as the last is
    #: acknowledged. One command per write is too slow over BLE, where a
    #: write takes ~60 ms whatever its size. The machine keeps everything
    #: it is sent, even while paused, so nothing waits on it until the
    #: end of the job, when the protocol waits for it to finish. Needs a
    #: machine that answers state queries.
    stream = Bool().tag(config=True)


class GPGLProtocol(DeviceProtocol):
    config = Instance(GPGLConfig, ()).tag(config=True)

    #: Bytes per write when streaming, to fill one BLE write
    write_size = Int(180)

    #: Seconds to wait for the answer to a state query
    reply_timeout = Float(1.0)

    #: Seconds between state queries while waiting for the end of a job
    poll_interval = Float(0.25)

    #: Seconds the machine must stay ready to count as finished. It
    #: reports ready for a moment before starting a move and between some
    #: moves.
    settle_time = Float(1.0)

    #: Unanswered state queries in a row after which the machine is taken
    #: not to answer, and no longer waited on
    max_missed = Int(3)

    #: Whether writes are packed, which is only during a job: jogging
    #: sends each move at once
    _streaming = Bool()

    #: Commands for the next write
    _pending = Str()

    #: Replies collected up to their ETX
    _replies = Bytes()

    #: Future for the answer to a state query
    _state = Value()

    def streams_job(self):
        transport = self.transport
        return self.config.stream and not (
            transport is not None and transport.always_spools)

    async def write(self, data):
        if not self._streaming:
            return await super().write(data)
        if self._pending and (
                len(self._pending) + len(data) > self.write_size):
            await self._flush()
        self._pending += data

    async def command(self, cmd):
        """ Write one command, terminated as the config says. """
        if self.config.append_etx:
            await self.write(cmd + "\x03")
        else:
            await self.write("\x03" + cmd)

    async def send_commands(self, text):
        """ With append_etx each line is one command, terminated with ETX,
        since ETX cannot be typed in the settings. Otherwise the text goes
        as typed.

        """
        if not self.config.append_etx:
            return await self.write(text)
        for line in text.splitlines():
            line = line.strip()
            if line:
                await self.command(line)

    async def init(self):
        self._streaming = False
        self._pending = ''
        await self.write("\x03")
        await self.command("H")

    async def start_job(self):
        self._streaming = self.streams_job()

    async def end_job(self):
        if not self._streaming:
            return
        self._streaming = False
        if self.transport is not None and not self.transport.connected:
            self._pending = ''
            return
        await self._flush()
        #: So the job is done when this returns, and disconnecting cannot
        #: cut it short
        await self.wait_until_done()

    async def move(self, x, y, z, absolute=True):
        await self.command("%s%i,%i" % ('D' if z else 'M', x, y))

    async def set_velocity(self, v):
        await self.command('!%i' % v)

    async def set_force(self, f):
        await self.command("FX%i,1" % f)

    async def set_pen(self, p):
        pass

    async def get_state(self):
        """ Ask the machine's state.

        Returns
        -------
        state: str or None
            '0' ready, '1' busy, '2' ready without media, '3' paused, or
            None if the machine did not answer.

        """
        self._state = asyncio.get_running_loop().create_future()
        try:
            await super().write(STATE)
            return await asyncio.wait_for(self._state, self.reply_timeout)
        except asyncio.TimeoutError:
            return None
        finally:
            self._state = None

    async def wait_until_done(self):
        """ Wait until the machine has run everything it was sent: until
        it stays ready for settle_time. A pause waits as long as it lasts.
        Gives up if the machine stops answering or the connection drops.

        """
        loop = asyncio.get_running_loop()
        ready_since, missed = None, 0
        while self.transport is None or self.transport.connected:
            state = await self.get_state()
            if state is None:
                missed += 1
                if missed >= self.max_missed:
                    log.warning("gpgl | no answer to state queries, not "
                                "waiting for the job to finish")
                    return
            else:
                missed = 0
            if state in ('0', '2'):
                if ready_since is None:
                    ready_since = loop.time()
                elif loop.time() - ready_since >= self.settle_time:
                    return
            elif state is not None:
                ready_since = None
            await asyncio.sleep(self.poll_interval)

    async def _flush(self):
        data, self._pending = self._pending, ''
        if data:
            await super().write(data)

    def data_received(self, data):
        self._replies += data
        while b'\x03' in self._replies:
            reply, self._replies = self._replies.split(b'\x03', 1)
            reply = reply.strip()
            if len(reply) == 1 and self._state is not None \
                    and not self._state.done():
                self._state.set_result(reply.decode())

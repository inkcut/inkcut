# -*- coding: utf-8 -*-
"""
Created on Jul 25, 2015

Thanks to Lex Wernars

@author: jrm
@author: lwernars
"""
import asyncio

from atom.api import Bool, Bytes, Float, Instance, Int, List, Str, Value
from inkcut.core.api import Model, log
from inkcut.device.plugin import DeviceProtocol

#: Asks for the machine's state, which it answers at once: 0 ready,
#: 1 busy, 2 ready without media, 3 paused.
STATE = "\x1b\x05"

#: Asks which tool is in each holder (Cameo 4 and later)
TOOLS = "\x1b\x15"

#: Tool codes a Cameo 4 reports for each holder
TOOL_EMPTY = 0
TOOL_AUTOBLADE = 2
TOOL_NAMES = {
    0: 'Empty',
    1: 'Ratchet blade',
    2: 'AutoBlade',
    3: 'Deep-cut blade',
    4: 'Kraft blade',
    5: 'Rotary blade',
    7: 'Pen',
    255: 'Error',
}


def to_machine_units(value, per_unit, highest):
    """ Round value to the nearest whole machine unit, from 1 to highest
    (no upper limit if highest is 0).

    """
    units = int(value / per_unit + 0.5)
    return max(1, min(highest or units, units))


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

    #: Set the AutoBlade in tool holder 1 to autoblade_depth before each
    #: job. The machine taps the blade against a post to turn it.
    autoblade = Bool().tag(config=True)

    #: AutoBlade depth, 0-10 as on the blade's scale
    autoblade_depth = Int(3).tag(config=True)

    #: Machine force unit in grams, and the highest unit. Inkcut's force
    #: is in grams; GPGL machines take their own scale, which differs
    #: between them, so drivers set these. 0 sends force unconverted.
    force_grams_per_unit = Float().tag(config=True)
    force_max = Int().tag(config=True)

    #: Machine speed unit in mm/s, and the highest unit. Inkcut's speed is
    #: in in/s, the only unit its settings offer. 0 sends it unconverted.
    speed_mm_s_per_unit = Float().tag(config=True)
    speed_max = Int().tag(config=True)


class GPGLProtocol(DeviceProtocol):
    config = Instance(GPGLConfig, ()).tag(config=True)

    #: Bytes per write when streaming, to fill one BLE write
    write_size = Int(180)

    #: Seconds to wait for the machine to answer a query
    reply_timeout = Float(2.0)

    #: Seconds between state queries while waiting for the end of a job
    poll_interval = Float(0.25)

    #: Seconds the machine must stay ready to count as finished. It
    #: reports ready for a moment before starting a move and between some
    #: moves.
    settle_time = Float(1.0)

    #: Unanswered state queries in a row after which the machine is taken
    #: not to answer, and no longer waited on
    max_missed = Int(3)

    #: Tool code per holder from the last get_tools, empty if unknown
    tools = List()

    #: Whether writes are packed, which is only during a job: jogging
    #: sends each move at once
    _streaming = Bool()

    #: Commands for the next write
    _pending = Str()

    #: Replies collected up to their ETX
    _replies = Bytes()

    #: Future for the answer to a state query
    _state = Value()

    #: Future for the answer to any other query
    _reply = Value()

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
        if self.config.autoblade:
            await self.set_autoblade_depth(self.config.autoblade_depth)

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
        await self.command('!%i' % self.machine_speed(v))

    async def set_force(self, f):
        await self.command("FX%i,1" % self.machine_force(f))

    def machine_force(self, grams):
        """ Force as sent: in machine units if the driver gave a scale. """
        c = self.config
        if not c.force_grams_per_unit:
            return grams
        return to_machine_units(grams, c.force_grams_per_unit, c.force_max)

    def machine_speed(self, in_s):
        """ Speed as sent: in machine units if the driver gave a scale. """
        c = self.config
        if not c.speed_mm_s_per_unit:
            return in_s
        return to_machine_units(in_s * 25.4, c.speed_mm_s_per_unit, c.speed_max)

    async def set_pen(self, p):
        pass

    async def set_autoblade_depth(self, depth):
        """ Select tool holder 1 and turn its AutoBlade to depth. Skipped
        if the machine reports a different tool there; machines that do
        not answer get the commands anyway.

        """
        tools = await self.get_tools()
        if tools and tools[0] not in (TOOL_AUTOBLADE, TOOL_EMPTY):
            log.warning("gpgl | AutoBlade depth not set, tool holder 1 "
                        "has tool {}".format(tools[0]))
            return
        depth = max(0, min(10, depth))
        log.debug("gpgl | AutoBlade depth {}".format(depth))
        await self.command("J1")
        await self.command("TF%i,1" % depth)

    async def get_tools(self):
        """ Ask which tool is in each holder (Cameo 4 and later).

        Returns
        -------
        tools: list or None
            Tool code per holder, or None if the machine did not answer.

        """
        reply = await self.query(TOOLS)
        tools = None
        if reply is not None:
            try:
                tools = [int(t) for t in reply.decode().split(',')]
            except ValueError:
                log.warning("gpgl | unexpected tool reply {}".format(reply))
        self.tools = tools or []
        return tools

    async def query(self, cmd):
        """ Send a query and return the machine's reply without its ETX,
        or None if no reply comes within reply_timeout. Sent at once, ahead
        of any commands waiting to be streamed.

        """
        self._reply = asyncio.get_running_loop().create_future()
        try:
            await super().write(cmd)
            return await asyncio.wait_for(self._reply, self.reply_timeout)
        except asyncio.TimeoutError:
            log.debug("gpgl | no reply to {!r}".format(cmd))
            return None
        finally:
            self._reply = None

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
            if len(reply) == 1:
                #: A state
                if self._state is not None and not self._state.done():
                    self._state.set_result(reply.decode())
            elif self._reply is not None and not self._reply.done():
                self._reply.set_result(reply)

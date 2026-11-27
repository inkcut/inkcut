import asyncio
import pytest
from io import BytesIO
from atom.api import Bool, Bytes, List
from inkcut.device.plugin import DebugTransport
from inkcut.device.protocols.hpgl import HPGLProtocol
from inkcut.device.protocols.dmpl import DMPLProtocol
from inkcut.device.protocols.gpgl import GPGLProtocol, STATE


def expect_written(transport: DebugTransport, value: bytes):
    wrote = transport.buffer.getvalue()
    transport.buffer = BytesIO()
    assert wrote == value


async def test_hpgl_protocol():
    protocol = HPGLProtocol(scale=1)
    transport = DebugTransport(protocol=protocol)
    await transport.connect()
    expect_written(transport, b"IN;")

    await protocol.move(3, 2, 1)
    expect_written(transport, b"PD3,2;")
    await protocol.move(1, 4, 0)
    expect_written(transport, b"PU1,4;")

    await protocol.move(1, 2, 0, absolute=False)
    expect_written(transport, b"PR1,2;")

    await protocol.set_force(100)
    expect_written(transport, b"FS100;")

    await protocol.set_velocity(10)
    expect_written(transport, b"VS10;")

    await protocol.set_pen(1)
    expect_written(transport, b"SP1;")

    protocol.config.separate_z_moves = True
    await protocol.move(1, 2, 0)
    expect_written(transport, b"PU;PA1,2;")
    await protocol.move(2, 4, 1)
    expect_written(transport, b"PD;PA2,4;")

    await protocol.finish()
    expect_written(transport, b"IN;")


DMPL_TESTS = {
    1: b";:HAEC1EC1 BP100 V10  D3,2  U1,4 ",
    2: b" ;:ECN A L0 EC1 BP100 V10  D3,2  U1,4 ",
    3: b" ;:H A L0 EC1 BP100 V10  D3,2  U1,4 ",
    4: b" ;:H A L0 EC1 BP100 V10  D3,2  U1,4 ",
    6: b"IN;PA;EC1 BP100 V10 PD3,2;PU1,4;",
}

@pytest.mark.parametrize("mode", DMPL_TESTS.keys())
async def test_dmpl_protocol(mode):
    expected = DMPL_TESTS[mode]
    protocol = DMPLProtocol(scale=1)
    protocol.config.mode = mode
    transport = DebugTransport(protocol=protocol)
    await transport.connect()
    await protocol.set_pen(1)
    await protocol.set_force(100)
    await protocol.set_velocity(10)
    await protocol.move(3, 2, 1)
    await protocol.move(1, 4, 0)
    await protocol.finish()
    assert transport.buffer.getvalue() == expected



async def test_gpgl_protocol():
    protocol = GPGLProtocol()
    transport = DebugTransport(protocol=protocol)
    await transport.connect()
    expect_written(transport, b"H")
    await protocol.set_pen(1)
    expect_written(transport, b"")
    await protocol.set_force(100)
    expect_written(transport, b"FX100,1")
    await protocol.set_velocity(10)
    expect_written(transport, b"!10")
    await protocol.move(3, 2, 1)
    expect_written(transport, b"D3,2")
    await protocol.move(1, 4, 0)
    expect_written(transport, b"M1,4")
    await protocol.finish()


async def test_gpgl_append_etx():
    protocol = GPGLProtocol()
    protocol.config.append_etx = True
    transport = DebugTransport(protocol=protocol)
    await transport.connect()
    expect_written(transport, b"\x03H\x03")
    await protocol.move(1, 4, 0)
    expect_written(transport, b"M1,4\x03")


class FakeCameo(DebugTransport):
    """ Answers state queries with the next of `states`, repeating the
    last. Records the other writes. """
    states = List(default=[b'0'])
    writes = List()

    async def write(self, data):
        if data == STATE:
            state = self.states.pop(0) if len(self.states) > 1 \
                else self.states[0]
            if state is not None:
                asyncio.get_running_loop().call_soon(
                    self.protocol.data_received, state + b'\x03')
            return
        self.writes.append(data)


async def gpgl_stream(**kwargs):
    protocol = GPGLProtocol(poll_interval=0.01, settle_time=0.05,
                            reply_timeout=0.05, **kwargs)
    protocol.config.append_etx = True
    protocol.config.stream = True
    transport = FakeCameo(protocol=protocol)
    await transport.connect()
    transport.writes = []
    return protocol, transport


async def test_gpgl_stream_packs():
    protocol, transport = await gpgl_stream()
    await protocol.start_job()
    for i in range(40):
        await protocol.move(i, i, 1)
    await protocol.finish()
    await protocol.end_job()
    assert ''.join(transport.writes) == ''.join(
        'D%i,%i\x03' % (i, i) for i in range(40))
    assert len(transport.writes) > 1
    for w in transport.writes:
        assert len(w) <= protocol.write_size
    #: Full writes, apart from the last
    assert all(len(w) > protocol.write_size - 12
               for w in transport.writes[:-1])


async def test_gpgl_stream_off():
    #: Without streaming, or while jogging, each command goes at once
    protocol, transport = await gpgl_stream()
    await protocol.move(1, 2, 0)
    assert transport.writes == ['M1,2\x03']
    protocol.config.stream = False
    await protocol.start_job()
    await protocol.move(3, 4, 1)
    await protocol.finish()
    await protocol.end_job()
    assert transport.writes == ['M1,2\x03', 'D3,4\x03']


async def test_gpgl_stream_spooled():
    #: A printer queue never answers, so no streaming there
    protocol, transport = await gpgl_stream()
    transport.always_spools = True
    assert not protocol.streams_job()


async def test_gpgl_stream_waits_for_the_end():
    #: Busy, a pause, and a moment's ready between moves are waited out
    protocol, transport = await gpgl_stream()
    transport.states = [b'1', b'3', b'3', b'0', b'1', b'1'] + [b'0'] * 10
    await protocol.start_job()
    await protocol.move(1, 2, 1)
    await protocol.finish()
    await asyncio.wait_for(protocol.end_job(), 2)
    assert set(transport.states) == {b'0'}


async def test_gpgl_stream_no_answer():
    #: A machine that does not answer state queries is not waited on
    protocol, transport = await gpgl_stream()
    transport.states = [None]
    await protocol.start_job()
    await protocol.move(1, 2, 1)
    await protocol.finish()
    await asyncio.wait_for(protocol.end_job(), 2)


async def test_gpgl_send_commands():
    #: With append_etx each line of the settings is one command
    protocol, transport = await gpgl_stream()
    await protocol.send_commands('FN0\n  TB50,0 \r\n\n\\0,0\n')
    assert transport.writes == ['FN0\x03', 'TB50,0\x03', '\\0,0\x03']


async def test_gpgl_send_commands_as_typed():
    protocol, transport = await gpgl_stream()
    protocol.config.append_etx = False
    await protocol.send_commands('FN0\nTB50,0')
    assert transport.writes == ['FN0\nTB50,0']


async def test_gpgl_after_job_commands_streamed():
    #: Commands sent after the job but before end_job go in the stream,
    #: ahead of the wait for the machine to finish
    protocol, transport = await gpgl_stream()
    await protocol.start_job()
    await protocol.move(1, 2, 1)
    await protocol.finish()
    await protocol.send_commands('L0\nJ1')
    assert transport.writes == []
    await protocol.end_job()
    assert transport.writes == ['D1,2\x03L0\x03J1\x03']


class CameoTransport(DebugTransport):
    """ Answers the tool query like a Cameo 4 would, after a write. """
    tools_reply = Bytes(b' 2, 0\x03')

    async def write(self, data):
        await super().write(data)
        if data == "\x1b\x15" and self.tools_reply:
            self.protocol.data_received(self.tools_reply)


async def gpgl_on(transport_cls=DebugTransport, **config):
    protocol = GPGLProtocol(reply_timeout=0.1)
    for k, v in config.items():
        setattr(protocol.config, k, v)
    transport = transport_cls(protocol=protocol)
    await transport.connect()
    expect_written(transport, b"\x03\x03H")
    return protocol, transport


async def test_gpgl_autoblade_off():
    protocol, transport = await gpgl_on(CameoTransport)
    await protocol.start_job()
    expect_written(transport, b"")


async def test_gpgl_autoblade_sets_depth():
    protocol, transport = await gpgl_on(
        CameoTransport, autoblade=True, autoblade_depth=3)
    await protocol.start_job()
    expect_written(transport, b"\x1b\x15\x03J1\x03TF3,1")
    assert protocol.tools == [2, 0]


async def test_gpgl_autoblade_skips_other_tool():
    protocol, transport = await gpgl_on(CameoTransport, autoblade=True)
    transport.tools_reply = b' 1, 0\x03'
    await protocol.start_job()
    expect_written(transport, b"\x1b\x15")
    assert protocol.tools == [1, 0]


async def test_gpgl_autoblade_no_reply():
    #: A machine that does not answer still gets the depth
    protocol, transport = await gpgl_on(autoblade=True, autoblade_depth=5)
    await protocol.start_job()
    expect_written(transport, b"\x1b\x15\x03J1\x03TF5,1")
    assert protocol.tools == []


async def test_gpgl_autoblade_depth_clamped():
    protocol, transport = await gpgl_on(CameoTransport)
    await protocol.set_autoblade_depth(12)
    expect_written(transport, b"\x1b\x15\x03J1\x03TF10,1")


async def test_gpgl_reply_split_across_packets():
    protocol, transport = await gpgl_on()

    async def answer():
        protocol.data_received(b'CAMEO 4 ')
        protocol.data_received(b'PLUS\x03')
    reply = asyncio.ensure_future(protocol.query("FG"))
    await asyncio.sleep(0)
    await answer()
    assert await reply == b'CAMEO 4 PLUS'


async def test_gpgl_force_speed_unconverted():
    #: Without a driver scale, values go out as before (Graphtec drivers)
    protocol, transport = await gpgl_on()
    await protocol.set_force(40)
    expect_written(transport, b"\x03FX40,1")
    await protocol.set_velocity(4)
    expect_written(transport, b"\x03!4")


async def test_gpgl_force_speed_converted():
    protocol, transport = await gpgl_on(
        force_grams_per_unit=7, force_max=33,
        speed_mm_s_per_unit=100, speed_max=30)
    await protocol.set_force(40)  # 40/7 = 5.7
    expect_written(transport, b"\x03FX6,1")
    await protocol.set_velocity(8)  # 203 mm/s
    expect_written(transport, b"\x03!2")
    await protocol.set_force(1000)
    expect_written(transport, b"\x03FX33,1")
    await protocol.set_force(1)
    expect_written(transport, b"\x03FX1,1")
    await protocol.set_velocity(1000)
    expect_written(transport, b"\x03!30")


async def test_gpgl_stream_autoblade():
    #: The tool query goes at once, and the depth in the stream after the
    #: before job commands
    protocol, transport = await gpgl_stream()
    protocol.config.autoblade = True
    protocol.config.autoblade_depth = 3
    await protocol.start_job()
    await protocol.end_job()
    assert transport.writes == ['\x1b\x15', 'J1\x03TF3,1\x03']

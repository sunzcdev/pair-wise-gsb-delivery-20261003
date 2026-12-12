from __future__ import absolute_import
from __future__ import print_function

import os

import veriloggen
from veriloggen import *
from veriloggen.types.skidbuffer import SkidBuffer


def mkTest(depth=1, reset_width=20):
    m = Module('test')
    clk = m.Reg('CLK', initval=0)
    rst = m.Reg('RST', initval=0)

    s_valid = m.Reg('s_valid', initval=0)
    s_data = m.Reg('s_data', 8, initval=0)
    m_ready = m.Reg('m_ready', initval=0)

    valid = s_valid
    data = s_data
    ready = None

    for i in range(depth):
        sb = SkidBuffer(m, clk, rst, valid, m_ready,
                        data, prefix='sb_%d' % i)
        valid = sb.valid
        data = sb[0]
        ready = sb.ready

    clear = m.Reg('clear', initval=1)
    sink_count = m.Reg('sink_count', 8, initval=0)
    sink_data = m.Reg('sink_data', 8, initval=0)

    m.Always(Posedge(clk))(
        If(clear)(
            sink_count(0),
            sink_data(0),
        ).Else(
            If(Ands(valid, m_ready))(
                sink_count.inc(),
                sink_data(data),
            )
        )
    )

    m.Initial(
        rst(1),
        clear(1),
        sink_count(0),
        sink_data(0),
        Delay(20),
        rst(0),
        clear(0),

        Delay(10),
        s_data(0xa1),
        s_valid(1),
        Delay(10),
        s_valid(0),
        Delay(45),

        m_ready(1),
        rst(1),
        Delay(reset_width),
        rst(0),
        Delay(80),
        Systask('display', '# reset_sink:%d valid:%d ready:%d',
                sink_count, valid, ready),

        s_data(0xb2),
        s_valid(1),
        Delay(10),
        s_valid(0),
        Delay(100),
        Systask('display', '# final_sink:%d data:%d',
                sink_count, sink_data),
        Systask('finish'),
    )

    simulation.setup_clock(m, clk, hperiod=5)
    return m


def run(depth=1, reset_width=20, simtype='iverilog'):
    veriloggen.reset()
    test = mkTest(depth=depth, reset_width=reset_width)
    sim = simulation.Simulator(test, sim=simtype)
    return sim.run(outputfile='skidbuffer_reset.out')


if __name__ == '__main__':
    print(run())

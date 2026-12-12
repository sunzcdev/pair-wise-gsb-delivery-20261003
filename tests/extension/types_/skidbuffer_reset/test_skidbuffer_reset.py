from __future__ import absolute_import
from __future__ import print_function

import skidbuffer_reset


def test(request):
    simtype = request.config.getoption('--sim')

    for depth in (1, 2, 4):
        for reset_width in (10, 20, 40):
            rslt = skidbuffer_reset.run(depth=depth,
                                        reset_width=reset_width,
                                        simtype=simtype)

            assert '# reset_sink:  0 valid:0 ready:1' in rslt
            assert '# final_sink:  1 data:178' in rslt

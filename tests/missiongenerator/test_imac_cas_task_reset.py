"""Root route changes notify CAS without making IMAC depend on that plugin."""

import pytest

from .test_imac_dcs import runtime, start


@pytest.mark.parametrize(
    "action,expected", [("avoid", 1), ("resume", 2), ("recover", 2)]
)
@pytest.mark.parametrize("reject_notification", [False, True])
def test_root_route_reset_notifies_cas_and_preserves_imac_orders(
    action: str, expected: int, reject_notification: bool
) -> None:
    lua = runtime()
    lua.globals().action = action
    lua.globals().rejectNotification = reject_notification
    lua.execute("""
        resets={}
        RealisticCAS={nativeRootReset=function(name)
          resets[#resets+1]=name
          if rejectNotification then error('CAS callback failure') end
        end}
        cap.velocity.x=300
        sam=add('SAM',1,28000,false);sam.alt=0
        cfg.threats={{name='SAM-unit',group='SAM',side=1,known=true,radius=5000,ceiling=20000}}
    """)
    start(lua)
    lua.execute("""
        tick(5)
        assert(EscalationIMAC.instance.states.CAP.order.kind=='samAvoid')
        cap.velocity.x=0
        if action=='resume' then
          sam.life=0;tick(15);tick(75)
          assert(EscalationIMAC.instance.states.CAP.order==nil)
        elseif action=='recover' then
          cap.fuel=.05;tick(15)
          assert(EscalationIMAC.instance.states.CAP.finished)
        end
        for _,name in ipairs(resets) do assert(name=='CAP') end
        if rejectNotification then
          assert(table.concat(logs,';'):find('CAS callback failure',1,true))
        end
    """)
    assert lua.eval("#resets") == expected
    assert lua.eval("#groups.CAP.rtbs") == expected

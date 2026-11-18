# Phoebus (Jython) script of the REDD Pretune window (opi/accumulator/pretune)
# Makes the modules in the display folder importable.
import os, sys
from org.csstudio.display.builder.model import DisplayModel
_p = widget.getDisplayModel().getUserData(DisplayModel.USER_DATA_INPUT_FILE)
if _p:
    _p = '%s' % _p
    if _p.startswith('file:'):
        _p = _p[5:]
        while _p.startswith('//'):
            _p = _p[1:]
    _d = os.path.dirname(_p)
    if _d not in sys.path:
        sys.path.insert(0, _d)
import pt_phoebus

# Selection PVs of the two tables: 0 search results, 1 pretune table
def _sel(pv):
    try:
        return pt_phoebus.nomi_da_vtable(pv.read())
    except Exception:
        return []


pt_phoebus.contesto(widget, pvs[0]).selezione(_sel(pvs[0]), _sel(pvs[1]))

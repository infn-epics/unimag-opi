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

# Input PVs (in the order declared in the .bob):
#   0 search text, 1 number of steps, 2 value, 3 delay [s], 4 description, 5 file
from org.csstudio.display.builder.runtime.script import PVUtil


def _num(pv):
    try:
        return PVUtil.getDouble(pv)
    except Exception:
        return None


def _txt(pv):
    try:
        return PVUtil.getString(pv)
    except Exception:
        return ''


pt_phoebus.contesto(widget, pvs[0]).ingressi({
    'cerca': _txt(pvs[0]),
    'n_step': _num(pvs[1]),
    'valore': _num(pvs[2]),
    'ritardo': _num(pvs[3]),
    'descrizione': _txt(pvs[4]),
    'file': _txt(pvs[5]),
})

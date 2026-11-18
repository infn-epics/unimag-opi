# -*- coding: utf-8 -*-
"""Prova degli script di collegamento (pt_phoebus.py) con un finto Phoebus.

Le API Java (PVUtil, ScriptUtil, DisplayModel, WidgetColor) sono sostituite
da imitazioni minime: si verifica la LOGICA del collegamento (flusso dei
comandi, stato, PV scritte), non il comportamento reale di Phoebus.
"""
import os
import csv
import sys
import types
import math

import pytest

QUI = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(QUI)
sys.path.insert(0, BASE)


# ------------------------------------------------------------ finto Phoebus
class FakePV(object):
    def __init__(self, nome, valore):
        self.nome, self.valore = nome, valore

    def write(self, v):
        self.valore = v


class VTable(object):
    def __init__(self, righe):
        self.righe = righe

    def getRowCount(self):
        return len(self.righe)

    def getColumnCount(self):
        return 2

    def getColumnData(self, c):
        return JList([r[c] for r in self.righe])


class JList(list):
    def size(self):
        return len(self)

    def get(self, i):
        return self[i]


class Mondo(object):
    """PV di 'macchina' e stato dei dialoghi."""
    def __init__(self):
        self.pv = {}
        self.scritture = []
        self.risposta = True
        self.dialoghi = []
        self.salva_come = None


M = Mondo()


def _base(nome):
    return nome.split('(')[0]


class PVUtil(object):
    @staticmethod
    def createPV(nome, timeout):
        b = _base(nome)
        if b not in M.pv:
            init = float(nome[len(b) + 1:-1]) if '(' in nome else float('nan')
            M.pv[b] = FakePV(b, init)
        return M.pv[b]

    @staticmethod
    def getDouble(pv):
        return float(pv.valore)

    @staticmethod
    def getString(pv):
        return '%s' % pv.valore

    @staticmethod
    def writePV(nome, valore, timeout):
        M.scritture.append((nome, valore))
        PVUtil.createPV(nome, timeout).write(valore)


class ScriptUtil(object):
    @staticmethod
    def findWidgetByName(w, nome):
        return w.modello.widget(nome)

    @staticmethod
    def showConfirmationDialog(w, testo):
        M.dialoghi.append(('conferma', testo))
        return M.risposta

    @staticmethod
    def showErrorDialog(w, testo):
        M.dialoghi.append(('errore', testo))

    @staticmethod
    def showMessageDialog(w, testo):
        M.dialoghi.append(('messaggio', testo))

    @staticmethod
    def showSaveAsDialog(w, iniziale):
        M.dialoghi.append(('salva', iniziale))
        return M.salva_come


class Widget(object):
    def __init__(self, modello, nome):
        self.modello, self.nome, self.props = modello, nome, {}
        self.valore = None

    def setPropertyValue(self, k, v):
        self.props[k] = v

    def getPropertyValue(self, k):
        return self.nome if k == 'name' else self.props.get(k)

    def setValue(self, v):
        self.valore = v

    def getDisplayModel(self):
        return self.modello

    def getEffectiveMacros(self):
        return types.SimpleNamespace(getValue=lambda n: {'DID': 'DID7'}.get(n))


class Modello(object):
    USER_DATA_INPUT_FILE = 'input'

    def __init__(self, path):
        self.ud = {'input': 'file:' + path}
        self.w = {}

    def getUserData(self, k):
        return self.ud.get(k)

    def setUserData(self, k, v):
        self.ud[k] = v

    def widget(self, nome):
        if nome not in self.w:
            self.w[nome] = Widget(self, nome)
        return self.w[nome]


def _installa_moduli():
    pk = 'org.csstudio.display.builder'
    for nome in ['org', 'org.csstudio', pk, pk + '.runtime', pk + '.runtime.script', pk + '.model',
                 pk + '.model.properties']:
        sys.modules.setdefault(nome, types.ModuleType(nome))
    sys.modules[pk + '.runtime.script'].PVUtil = PVUtil
    sys.modules[pk + '.runtime.script'].ScriptUtil = ScriptUtil
    sys.modules[pk + '.model'].DisplayModel = Modello
    sys.modules[pk + '.model.properties'].WidgetColor = lambda r, g, b: (r, g, b)


class FakeMagapply(object):
    """Come magapply.apply: scrive CURRENT_SP; il readback 'segue' se non bloccato."""
    chiamate = []
    bloccati = set()

    @classmethod
    def apply(cls, devices, tolerance=0.1, force_current=False, timeout=30.0, **kw):
        cls.chiamate.append((devices, tolerance, timeout))
        res = {'applied': [], 'current_timeout': [], 'errors': [], 'zero_timeout': [], 'state_timeout': []}
        for d in devices:
            M.pv[d['base'] + ':CURRENT_SP'].valore = d['current']
            if d['base'] in cls.bloccati:
                res['current_timeout'].append(d['base'])
            else:
                M.pv[d['base'] + ':CURRENT_RB'].valore = d['current']
                res['applied'].append(d['base'])
        return res

    @staticmethod
    def incomplete(res):
        return bool(res['current_timeout'] or res['errors'])

    @staticmethod
    def summary(res, n):
        return 'Current NOT within tolerance: ' + ', '.join(res['current_timeout'])


_installa_moduli()
sys.path.insert(0, QUI)
import fake_epik8sutil  # noqa: E402
sys.modules['epik8sutil'] = fake_epik8sutil
sys.modules['magapply'] = FakeMagapply
import pt_phoebus  # noqa: E402
DEPLOY = os.path.normpath(os.path.join(BASE, '..', '..', '..', '..', 'deploy', 'values.yaml'))


# ------------------------------------------------------------------- prove
def _apri_finestra(tmp_path, **modifiche):
    global M
    M = Mondo()
    FakeMagapply.chiamate = []
    FakeMagapply.bloccati = set()
    import yaml
    dati = yaml.safe_load(open(os.path.join(BASE, 'pretune_config.yaml'), encoding='utf-8'))
    dati.update(conffile=DEPLOY, simulation_dataset=os.path.join(BASE, 'sim_valori_iniziali.csv'),
                pretune_dir=str(tmp_path), log_file=str(tmp_path / 'reg.log'), readback_timeout_s=0.3)
    dati.update(modifiche)
    cfg = tmp_path / 'cfg.yaml'
    cfg.write_text(yaml.safe_dump(dati), encoding='utf-8')
    mod = Modello(os.path.join(BASE, 'pretune.bob'))
    w = mod.widget('script_ingressi')
    w.getEffectiveMacros = lambda: types.SimpleNamespace(
        getValue=lambda n: {'DID': 'DID7', 'PT_CONFIG': str(cfg)}.get(n))
    ctx = pt_phoebus.contesto(w)
    assert ctx.errore_avvio is None, ctx.errore_avvio
    return ctx, mod, tmp_path


pytestmark = pytest.mark.skipif(not os.path.isfile(DEPLOY), reason='deploy/values.yaml non disponibile')


@pytest.fixture
def finestra(tmp_path):
    return _apri_finestra(tmp_path)


def ingressi(ctx, **kw):
    CTX['ctx'] = ctx
    v = dict(ctx.inp)
    v.update(kw)
    ctx.ingressi(v)


CTX = {}


def sp(nome, ctx=None):
    ctx = ctx or CTX['ctx']
    return M.pv[ctx.cfg.pv_sp(nome, ctx.info[nome]['prefix'])].valore


def test_flusso_relativo(finestra):
    ctx, mod, tmp = finestra
    assert mod.widget('lbl_modo').props['text'] == 'SIMULATION'
    ingressi(ctx, cerca='QUATR00[1-3]')
    assert sorted(ctx.risultati) == ['QUATR001', 'QUATR002', 'QUATR003']
    assert len(mod.widget('tbl_risultati').valore) == 3
    # selezione dalla tabella dei risultati (VTable) e aggiunta
    ctx.selezione(pt_phoebus.nomi_da_vtable(VTable([['QUATR001', ''], ['QUATR003', '']])), [])
    ctx.comando('cmd_aggiungi_sel')
    assert ctx.pt.nomi() == ['QUATR001', 'QUATR003']
    assert ctx.pt.trova('QUATR001').prefix == 'DAFNE:TL:MAG:OCEME642'
    assert mod.widget('tbl_risultati').valore[0][1] == 'TR'
    assert ctx.pt.trova('QUATR001').sp == 80.0          # letto dalla PV simulata
    # variazione +4 a tutte (nessuna riga selezionata -> conferma)
    ingressi(ctx, valore=4.0, n_step=4.0)
    ctx.comando('cmd_imposta_delta')
    assert mod.widget('lbl_tipo').props['text'] == 'RELATIVE'
    # finale non ammesso su un relativo
    ctx.selezione([], ['QUATR001'])
    ctx.comando('cmd_imposta_finale')
    assert M.dialoghi[-1][0] == 'errore' and 'RELATIVE' in M.dialoghi[-1][1]
    # armo e step
    ctx.comando('cmd_arma')
    assert ctx.pt.armato and mod.widget('cmd_aggiungi_sel').props['enabled'] is False
    ctx.comando('cmd_step_avanti')
    assert sp('QUATR001') == 81.0 and sp('QUATR003') == -52.0
    ctx.comando('cmd_step_indietro')
    assert sp('QUATR001') == 80.0
    ingressi(ctx, ritardo=0.0)
    ctx.comando('cmd_esegui_fine')
    assert ctx.pt.k == 4 and sp('QUATR001') == 84.0 and sp('QUATR003') == -49.0
    ctx.comando('cmd_torna_inizio')
    assert ctx.pt.k == 0 and sp('QUATR001') == 80.0
    ctx.comando('cmd_disarma')
    assert not ctx.pt.armato
    reg = open(str(tmp / 'reg.log')).read()
    assert 'ARMED relative' in reg and 'step 3 -> 4' in reg


def test_incoerenza_ferma_la_sequenza(finestra):
    ctx, mod, tmp = finestra
    ingressi(ctx, cerca='QUATT001')
    ctx.comando('cmd_aggiungi_sel')                       # un solo risultato: aggiunto senza selezione
    ingressi(ctx, valore=40.0, n_step=5.0, ritardo=0.0)
    ctx.comando('cmd_imposta_finale')
    ctx.comando('cmd_arma')
    ctx.comando('cmd_step_avanti')
    assert sp('QUATT001') == 36.0
    M.pv[ctx.cfg.pv_sp('QUATT001', 'DAFNE:TL:MAG:OCEME642')].valore = 30.0     # qualcuno tocca il magnete
    M.risposta = False
    ctx.comando('cmd_step_avanti')                       # domanda di conferma -> no
    assert ctx.pt.k == 1 and sp('QUATT001') == 30.0
    M.risposta = True
    ctx.comando('cmd_esegui_fine')                       # primo step interattivo -> si'
    assert ctx.pt.k == 5 and sp('QUATT001') == 40.0


def test_limiti_bloccano_armo(finestra):
    ctx, mod, tmp = finestra
    ingressi(ctx, cerca='CHHTM002')
    ctx.comando('cmd_aggiungi_sel')
    ingressi(ctx, valore=8.0, n_step=2.0)
    ctx.comando('cmd_imposta_finale')
    ctx.comando('cmd_arma')                              # da -1 a 8 in 2 step: 4.5 A/step > 1
    assert not ctx.pt.armato
    assert 'at least 9 steps' in M.dialoghi[-1][1]


def test_salva_e_ricarica(finestra):
    ctx, mod, tmp = finestra
    ingressi(ctx, cerca='SPTA200?')
    ctx.comando('cmd_aggiungi_tutti')
    assert sorted(ctx.pt.nomi()) == ['SPTA2001', 'SPTA2002']
    ingressi(ctx, valore=-10.0, descrizione='prova setti', n_step=6.0)
    ctx.comando('cmd_imposta_delta')
    assert mod.widget('lbl_file').props['text'].startswith('* ')
    M.salva_come = str(tmp / 'setti')
    ctx.comando('cmd_salva')
    f = str(tmp / 'setti.yaml')
    assert os.path.isfile(f) and ctx.pt.file == f
    assert not mod.widget('lbl_file').props['text'].startswith('* ')
    ctx.comando('cmd_nuovo')
    assert not ctx.pt.elementi
    ingressi(ctx, file='setti.yaml')                     # relativo a cartella_pretune
    ctx.comando('cmd_carica')
    assert ctx.pt.tipo == 'relative' and ctx.pt.n_step == 6 and ctx.pt.descrizione == 'prova setti'
    assert ('loc://pt_nstep_DID7', 6) in M.scritture
    # dataset di macchina
    ingressi(ctx, file=os.path.join(BASE, 'sim_valori_iniziali.csv'))
    ctx.comando('cmd_carica')
    assert ctx.pt.tipo == 'absolute' and ctx.pt.file is None
    with open(os.path.join(BASE, 'sim_valori_iniziali.csv')) as source:
        expected = {row['Name'] for row in csv.DictReader(source) if row['State'] == 'ON'}
    assert set(ctx.pt.nomi()) == expected
    assert expected <= set(ctx.elenco)
    # dataset storico: nomi QUAA*00k allineati, modulo per gli unipolari
    f = tmp / 'eA.dat'
    f.write_text('QUAA*002\t281.500\t-\t2\nQUAA*001\t250.300\t+\t2\n')
    ingressi(ctx, file=str(f))
    ctx.comando('cmd_carica')
    assert ctx.pt.nomi() == ['QUAA-002', 'QUAA-001'] and ctx.pt.trova('QUAA-002').finale == 281.5
    # elementi sconosciuti: il file non viene caricato
    f.write_text('XYZ001\t1\t+\t2\n')
    ingressi(ctx, file=str(f))
    ctx.comando('cmd_carica')
    assert 'not in the configuration' in M.dialoghi[-1][1] and ctx.pt.nomi() == ['QUAA-002', 'QUAA-001']


def test_comandi_non_ammessi(finestra):
    ctx, mod, tmp = finestra
    ctx.comando('cmd_arma')
    assert 'has no elements' in M.dialoghi[-1][1]
    ctx.comando('cmd_step_avanti')
    assert 'arm the pretune' in M.dialoghi[-1][1]
    ctx.comando('cmd_rimuovi')
    assert M.dialoghi[-1][0] == 'errore'


def test_relativo_oltre_in_finestra(finestra):
    ctx, mod, tmp = finestra
    ingressi(ctx, cerca='QUATR001')
    ctx.comando('cmd_aggiungi_sel')
    ingressi(ctx, valore=2.0, n_step=2.0, ritardo=0.0)
    ctx.comando('cmd_imposta_delta')
    ctx.comando('cmd_arma')
    ctx.comando('cmd_esegui_fine')
    assert ctx.pt.k == 2 and sp('QUATR001') == 82.0
    n = len(M.dialoghi)
    ctx.comando('cmd_step_avanti')                       # oltre: chiede conferma
    assert M.dialoghi[n][0] == 'conferma' and 'BEYOND' in M.dialoghi[n][1]
    assert ctx.pt.k == 3 and sp('QUATR001') == 83.0
    assert '(BEYOND)' in mod.widget('lbl_step').props['text']
    ctx.comando('cmd_step_avanti')                       # gia' oltre: nessuna nuova domanda
    assert ctx.pt.k == 4 and sp('QUATR001') == 84.0
    ctx.comando('cmd_torna_inizio')
    assert ctx.pt.k == 0 and sp('QUATR001') == 80.0
    M.risposta = False
    ctx.comando('cmd_step_indietro')                     # sotto lo start: conferma negata
    assert ctx.pt.k == 0 and sp('QUATR001') == 80.0


def _pv_macchina(base, sp, stato='ON'):
    M.pv[base + ':CURRENT_SP'] = FakePV(base + ':CURRENT_SP', sp)
    M.pv[base + ':CURRENT_RB'] = FakePV(base + ':CURRENT_RB', sp)
    M.pv[base + ':STATE_RB'] = FakePV(base + ':STATE_RB', stato)


def test_macchina_con_magapply(tmp_path):
    ctx, mod, tmp = _apri_finestra(tmp_path, simulation=False)
    assert mod.widget('lbl_modo').props['text'] == 'MACHINE' and ctx.magapply is FakeMagapply
    _pv_macchina('ACC:MAG:DANFYSIK:QUAA-001', 250.0)
    _pv_macchina('ACC:MAG:DANFYSIK:QUAA-002', 281.5, 'STANDBY')
    ingressi(ctx, cerca='QUAA-00[12]')
    ctx.comando('cmd_aggiungi_tutti')
    ingressi(ctx, valore=1.0, n_step=2.0, ritardo=0.0)
    ctx.comando('cmd_imposta_delta')
    ctx.comando('cmd_arma')                              # QUAA-002 non ON: armo rifiutato
    assert not ctx.pt.armato and 'QUAA-002=STANDBY' in M.dialoghi[-1][1]
    M.pv['ACC:MAG:DANFYSIK:QUAA-002:STATE_RB'].valore = 'ON'
    ctx.comando('cmd_arma')
    assert ctx.pt.armato
    ctx.comando('cmd_step_avanti')
    dev, tol, tout = FakeMagapply.chiamate[-1]
    assert dev == [{'base': 'ACC:MAG:DANFYSIK:QUAA-001', 'current': 250.5, 'state': ''},
                   {'base': 'ACC:MAG:DANFYSIK:QUAA-002', 'current': 282.0, 'state': ''}]
    assert tol == 0.5 and tout == 0.3
    # readback che non arriva: la sequenza si ferma
    FakeMagapply.bloccati.add('ACC:MAG:DANFYSIK:QUAA-002')
    ctx.comando('cmd_esegui_fine')
    assert ctx.pt.k == 2 and 'Sequence stopped' in M.dialoghi[-1][1]
    reg = open(str(tmp / 'reg.log')).read()
    assert '[MACHINE]' in reg and 'STOPPED' in reg


def test_limite_unipolare_in_macchina(tmp_path):
    ctx, mod, tmp = _apri_finestra(tmp_path, simulation=False)
    _pv_macchina('ACC:MAG:DANFYSIK:SXPA-002', 3.0)
    ingressi(ctx, cerca='SXPA-002')
    ctx.comando('cmd_aggiungi_sel')
    ingressi(ctx, valore=-5.0, n_step=1.0)
    ctx.comando('cmd_imposta_delta')
    ctx.comando('cmd_arma')
    assert not ctx.pt.armato and 'minimum' in M.dialoghi[-1][1]

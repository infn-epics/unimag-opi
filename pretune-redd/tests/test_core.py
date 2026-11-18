# -*- coding: utf-8 -*-
"""Test della logica del pretune (Python 3 + pytest; PyYAML solo per il confronto)."""
import os
import sys
import math
import random

import pytest

QUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(QUI))
import pretune_core as core  # noqa: E402

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None


def cfg(**kw):
    return core.Config(kw, base_dir=QUI)


# ----------------------------------------------------------------- mini YAML
CASI_YAML = [
    "a: 1\nb: -2.5\nc: ciao\nd: \"x: y # non commento\"\ne: 'it''s'\nf: null\ng: true\n",
    "elementi:\n  - {nome: \"DHSA*001\", finale: 615.0}\n  - {nome: QUATM001, delta: -1.0e-05}\n",
    "elementi:\n- nome: A\n  delta: 1\n- nome: B\n  delta: 2  # commento\n",
    "lista: [1, 2.0, 'tre', \"quattro\"]\nmappa: {x: 1, y: [a, b]}\n",
    "annidata:\n  livello1:\n    k: v\n  altro: 3\nultima: fine\n",
    "limiti:\n  - pattern: \"QUA*\"\n    min: -300\n    max: 300\n    max_passo: 5\n",
    "pv: loc://pretune_sim_{nome_pv}\nalias_pv:\n  \"DHSA*001\": DHSA_FAM\n",
    "# solo commento\nx: 1 # c\ny: \"#non commento\"\n",
    "vuoti:\n  a:\n  b: 1\n",
]


@pytest.mark.skipif(yaml is None, reason='PyYAML non disponibile')
@pytest.mark.parametrize('testo', CASI_YAML)
def test_yaml_come_pyyaml(testo):
    assert core.yaml_load(testo) == yaml.safe_load(testo)


def test_yaml_errori():
    with pytest.raises(core.PretuneError):
        core.yaml_load('a: "aperta\n')
    with pytest.raises(core.PretuneError):
        core.yaml_load('a: 1\n   b: 2\n')
    with pytest.raises(core.PretuneError):
        core.yaml_load('a: {x: 1\n')


def test_num_rilegge_uguale():
    rnd = random.Random(1)
    for _ in range(2000):
        x = rnd.choice([1, -1]) * 10 ** rnd.uniform(-8, 4) * rnd.random()
        s = core._num(x)
        assert float(s) == pytest.approx(x, rel=1e-11, abs=0)
        if yaml is not None:
            assert isinstance(yaml.safe_load(s), float)


# ----------------------------------------------------------------- ricerca
def test_cerca():
    el = {'QUATM001': 'Quadrupolo TM', 'QUATT002': '', 'DHSA*001': 'Dipoli accumulatore',
          'CHHTM001': 'correttore H'}
    import collections
    el = collections.OrderedDict(el)
    assert core.cerca(el, '') == list(el)
    assert core.cerca(el, 'quat') == ['QUATM001', 'QUATT002']
    assert core.cerca(el, 'QUAT?00[12]') == ['QUATM001', 'QUATT002']
    assert core.cerca(el, 'QUA*') == ['QUATM001', 'QUATT002']
    assert core.cerca(el, 'dhsa*001') == ['DHSA*001']
    assert core.cerca(el, 'tm, dipoli') == ['QUATM001', 'DHSA*001', 'CHHTM001']
    assert core.cerca(el, 're:^C') == ['CHHTM001']
    with pytest.raises(core.PretuneError):
        core.cerca(el, 're:(')


# ----------------------------------------------------------------- pretune
def pt_rel():
    p = core.Pretune(n_step=4)
    p.aggiungi(['A', 'B'])
    p.imposta_delta(['A'], 2.0)
    p.imposta_delta(['B'], -1.0)
    return p


def test_tipo_e_mescolanza():
    p = core.Pretune()
    p.aggiungi(['A', 'B'])
    assert p.tipo is None
    p.imposta_finale(['A'], 10)
    assert p.tipo == core.ASSOLUTO
    with pytest.raises(core.PretuneError):
        p.imposta_delta(['B'], 1)
    p.imposta_finale(['B'], 3)
    # convertire TUTTI gli elementi in variazioni e' permesso
    p.imposta_delta(['A', 'B'], 1)
    assert p.tipo == core.RELATIVO
    p.azzera(['A', 'B'])
    assert p.tipo is None


def test_step_relativo():
    c = cfg()
    p = pt_rel()
    p.arma({'A': 10.0, 'B': 5.0}, c)
    assert p.valori_step(0) == {'A': 10.0, 'B': 5.0}
    assert p.valori_step(2) == {'A': 11.0, 'B': 4.5}
    assert p.valori_step(4) == {'A': 12.0, 'B': 4.0}
    assert not p.incoerenze({'A': 10.0, 'B': 5.0}, 0.01)
    assert [x[0] for x in p.incoerenze({'A': 10.5, 'B': 5.0}, 0.01)] == ['A']


def test_step_assoluto_finale_esatto():
    c = cfg()
    p = core.Pretune(n_step=7)
    p.aggiungi(['A'])
    p.imposta_finale(['A'], 0.3)
    p.arma({'A': 0.1}, c)
    assert p.valori_step(7)['A'] == 0.3
    v = [p.valori_step(k)['A'] for k in range(8)]
    assert all(b > a for a, b in zip(v, v[1:]))


def test_arma_errori_e_limiti():
    c = cfg(limiti=[{'pattern': 'A', 'min': 0, 'max': 11.5}, {'pattern': 'B', 'max_passo': 0.2}])
    p = pt_rel()
    with pytest.raises(core.PretuneError) as e:
        p.arma({'A': 10.0, 'B': 5.0}, c)
    msg = str(e.value)
    assert 'maximum' in msg and 'at least 5 steps' in msg
    assert not p.armato
    with pytest.raises(core.PretuneError) as e:
        p.arma({'A': 10.0}, c)          # B non letto
    assert 'not available' in str(e.value)
    c2 = cfg(limiti=[{'pattern': 'B', 'max_passo': 0.2}])
    p.trova('B').sp = 5.0
    assert p.n_step_minimo(c2) == 5
    p.imposta_n_step(5)
    p.arma({'A': 10.0, 'B': 5.0}, c2)
    assert p.armato


def test_armato_blocca_modifiche():
    p = pt_rel()
    p.arma({'A': 0.0, 'B': 0.0}, cfg())
    for f in (lambda: p.aggiungi(['C']), lambda: p.imposta_delta(['A'], 1),
              lambda: p.imposta_n_step(9), lambda: p.rimuovi(['A'])):
        with pytest.raises(core.PretuneError):
            f()
    p.imposta_n_step(4)            # stesso valore: nessun errore
    p.disarma()
    p.imposta_n_step(9)


# ------------------------------------------------------------ salvataggio
def test_roundtrip(tmp_path):
    p = pt_rel()
    p.descrizione = 'Prova "virgolette" e àccènti'
    assert p.modificato
    f = str(tmp_path / 'sub' / 'x.yaml')
    p.salva(f, autore='antonio')
    assert not p.modificato
    q, avv = core.carica_file(f, cfg())
    assert q.tipo == core.RELATIVO and q.n_step == 4 and not avv
    assert [(e.nome, e.delta) for e in q.elementi] == [('A', 2.0), ('B', -1.0)]
    assert q.descrizione == p.descrizione and q.autore == 'antonio'
    if yaml is not None:
        d = yaml.safe_load(open(f, encoding='utf-8'))
        assert d['elements'][1] == {'name': 'B', 'delta': -1.0}
        assert d['type'] == 'relative' and d['steps'] == 4


def test_forme_alternative(tmp_path):
    f = tmp_path / 'a.yaml'
    f.write_text('type: absolute\nsteps: 3\nelements:\n  QUATM001: 12.5\n  "DHSA*001": 615\n')
    p, _ = core.carica_file(str(f), cfg())
    assert p.tipo == core.ASSOLUTO and p.trova('DHSA*001').finale == 615.0
    f.write_text('type: relative\nelements:\n- name: X\n  delta: 1\n')
    p, _ = core.carica_file(str(f), cfg(n_step_default=6))
    assert p.n_step == 6
    for testo in ('type: relative\nelements:\n- {name: X, final: 1}\n',
                  'type: boh\nelements: [{name: X, delta: 1}]\n',
                  'type: relative\nelements: []\n',
                  'type: relative\nelements: [{name: X, delta: abc}]\n',
                  'type: relative\nelements: [{name: X, delta: 1}, {name: X, delta: 2}]\n',
                  'type: relative\nsteps: 0\nelements: [{name: X, delta: 1}]\n',
                  'type: relative\nextra: 1\nelements: [{name: X, delta: 1}]\n'):
        f.write_text(testo)
        with pytest.raises(core.PretuneError):
            core.carica_file(str(f), cfg())


def test_file_con_chiavi_italiane(tmp_path):
    """I file scritti dalla prima versione (chiavi italiane) restano leggibili."""
    f = tmp_path / 'vecchio.yaml'
    f.write_text('formato: pretune-redd/1\ntipo: assoluto\nn_step: 4\ndescrizione: "x"\n'
                 'elementi:\n  - {nome: "QUATR001", finale: 80.5}\n')
    p, _ = core.carica_file(str(f), cfg())
    assert p.tipo == core.ASSOLUTO and p.n_step == 4 and p.trova('QUATR001').finale == 80.5
    f.write_text('tipo: relativo\nelementi: {A: 1.0}\n')
    p, _ = core.carica_file(str(f), cfg())
    assert p.tipo == core.RELATIVO and p.trova('A').delta == 1.0


def test_config_chiavi_inglesi():
    c = core.Config({'simulation': False, 'default_steps': 4, 'dat_current': 'as_is',
                     'limits': [{'pattern': 'Q*', 'max_step': 2}]})
    assert c.simulazione is False and c.n_step_default == 4 and c.dataset_macchina_valore == 'corrente'
    assert c.regole('Q1') == [{'pattern': 'Q*', 'max_passo': 2}]
    with pytest.raises(core.PretuneError):
        core.Config({'limits': [{'pattern': 'Q*', 'max_passo_x': 2}]})


def test_dataset_macchina(tmp_path):
    f = tmp_path / 'eA.dat'
    f.write_text('QUAA*002\t281.500\t-\t2\nCHHA4001\t-1.500\t*\t2\nriga rotta\n')
    p, avv = core.carica_file(str(f), cfg())
    assert p.tipo == core.ASSOLUTO and p.file is None
    assert p.trova('QUAA*002').finale == -281.5      # default: corrente_firmata
    assert any('ignored' in a for a in avv)
    p, _ = core.carica_file(str(f), cfg(dataset_macchina_valore='corrente'))
    assert p.trova('QUAA*002').finale == 281.5
    assert p.trova('CHHA4001').finale == -1.5


DEPLOY = os.path.normpath(os.path.join(QUI, '..', '..', '..', '..', '..', 'deploy', 'values.yaml'))


def test_config_pv():
    c = cfg(simulazione=False)
    assert c.pv_sp('QUAA-001', 'ACC:MAG:DANFYSIK') == 'ACC:MAG:DANFYSIK:QUAA-001:CURRENT_SP'
    assert c.pv_rb('QUATR001', 'DAFNE:TL:MAG:OCEME642') == 'DAFNE:TL:MAG:OCEME642:QUATR001:CURRENT_RB'
    assert c.pv_st('X', 'P') == 'P:X:STATE_RB'
    assert c.pv_sp('X') == 'X:CURRENT_SP'
    c = cfg()
    assert c.pv_sp('QUAA-001', 'ACC:MAG:DANFYSIK') == 'loc://pretune_sim:ACC:MAG:DANFYSIK:QUAA-001'
    with pytest.raises(core.PretuneError):
        cfg(chiave_sbagliata=1)


def test_percorsi_con_variabili(monkeypatch):
    c = cfg()
    monkeypatch.setenv('OPIDATA', '/dati/opi')
    assert c.percorso('${OPIDATA}/redd-pretune') == '/dati/opi/redd-pretune'
    monkeypatch.delenv('OPIDATA')
    assert c.percorso('${OPIDATA}/redd-pretune') == os.path.expanduser('~') + '/redd-pretune'


IOCS = [
    {'name': 'dan', 'iocprefix': 'ACC:MAG:DANFYSIK', 'devgroup': 'mag', 'devtype': 'sys80it',
     'zones': 'ACCUMULATOR', 'facility': 'REDD',
     'devices': [{'name': 'QUAA-002', 'geo': 215, 'magnets': ['QUAA102'],
                  'ps': {'current': {'max': 315}, 'polarity': {'mode': 'unipolar', 'sign': 'negative'}}},
                 {'name': 'DHSA-001', 'geo': 236,
                  'ps': {'current': {'max': 700}, 'polarity': {'mode': 'unipolar', 'sign': 'positive'}}}]},
    {'name': 'cor', 'iocprefix': 'DAFNE:TL:MAG:COR', 'devgroup': 'mag', 'zones': 'TR',
     'ps': {'current': {'max': 10}}, 'facility': 'REDD',
     'devices': [{'name': 'CHHTR001', 'geo': 5}, {'name': 'CVVTR001', 'geo': 6, 'facility': 'BTF'}]},
    {'name': 'off', 'iocprefix': 'X', 'devgroup': 'mag', 'disable': True, 'devices': [{'name': 'Z'}]},
    {'name': 'bpm', 'iocprefix': 'Y', 'devgroup': 'diag', 'devices': [{'name': 'B'}]},
]


def test_dispositivi_da_conf():
    d = core.dispositivi_da_conf(IOCS, 'mag', 'REDD')
    assert [x['nome'] for x in d] == ['CHHTR001', 'QUAA-002', 'DHSA-001']      # ordine geo, facility
    q = d[1]
    assert q['prefix'] == 'ACC:MAG:DANFYSIK' and q['unipolare'] and q['max'] == 315 and q['func'] == 'QUA'
    assert core.regole_da_dispositivo(q) == [{'pattern': 'ps:QUAA-002', 'min': 0.0, 'max': 315.0}]
    assert core.regole_da_dispositivo(d[0])[0]['min'] == -10.0
    assert len(core.dispositivi_da_conf(IOCS, 'mag', 'ALL')) == 4


@pytest.mark.skipif(yaml is None or not os.path.isfile(DEPLOY), reason='deploy/values.yaml non disponibile')
def test_configurazione_reale():
    sys.path.insert(0, QUI)
    import fake_epik8sutil as E
    dati = E.load_conf(DEPLOY)
    d = core.dispositivi_da_conf(E.conf_to_iocs(DEPLOY, None, dati), 'mag', 'REDD', dati.get('facility'))
    nomi = [x['nome'] for x in d]
    assert len(nomi) == len(set(nomi)) and len(nomi) > 60
    for n in ('QUAA-001', 'DHSA-001', 'QUATR001', 'SPTA2001', 'CHHA4001'):
        assert n in nomi


def test_limiti_da_configurazione():
    c = cfg()
    c.regole_extra['Q'] = core.regole_da_dispositivo({'nome': 'Q', 'max': 300, 'unipolare': True})
    p = core.Pretune(n_step=2)
    p.aggiungi(['Q'])
    p.imposta_delta(['Q'], -20)
    with pytest.raises(core.PretuneError) as e:
        p.arma({'Q': 10.0}, c)                  # finirebbe a -10: sotto lo zero di un unipolare
    assert 'minimum' in str(e.value)


def test_csv_restore_e_nomi(tmp_path):
    f = tmp_path / 'r.csv'
    f.write_text('Name,Prefix,Current,State\nQUAA-001,ACC:MAG:DANFYSIK,1.5,ON\n'
                 'DHSA-001,ACC:MAG:DANFYSIK,0.0,STANDBY\n')
    p, avv = core.carica_file(str(f), cfg())
    assert p.nomi() == ['QUAA-001'] and p.trova('QUAA-001').prefix == 'ACC:MAG:DANFYSIK'
    assert any('not ON' in a for a in avv)
    # dataset storico con nomi a asterisco e polarita'
    f = tmp_path / 'eA.dat'
    f.write_text('QUAA*002\t281.500\t-\t2\nCHHTR001\t-1.5\t*\t2\nNONESISTE\t1\t+\t2\n')
    p, _ = core.carica_file(str(f), cfg())
    info = dict((x['nome'], x) for x in core.dispositivi_da_conf(IOCS, 'mag', 'ALL'))
    elenco = dict((n, '') for n in info)
    rin, ign = core.risolvi_nomi(p, elenco, info)
    assert rin == ['QUAA*002 -> QUAA-002'] and ign == ['NONESISTE']
    assert p.trova('QUAA-002').finale == -281.5
    assert core.modulo_per_unipolari(p, info) == ['QUAA-002']
    assert p.trova('QUAA-002').finale == 281.5 and p.trova('CHHTR001').finale == -1.5
    assert p.trova('QUAA-002').prefix == 'ACC:MAG:DANFYSIK'


def test_prefisso_nel_file(tmp_path):
    p = core.Pretune(n_step=3)
    p.aggiungi(['QUAA-001'], prefissi={'QUAA-001': 'ACC:MAG:DANFYSIK'})
    p.imposta_delta(['QUAA-001'], 1.0)
    f = str(tmp_path / 'x.yaml')
    p.salva(f)
    q, _ = core.carica_file(f, cfg())
    assert q.trova('QUAA-001').prefix == 'ACC:MAG:DANFYSIK'


def test_file_distribuiti():
    """Config, esempi e valori di simulazione forniti con la finestra."""
    base = os.path.dirname(QUI)
    c = core.Config.carica(os.path.join(base, 'pretune_config.yaml'))
    for f in sorted(os.listdir(os.path.join(base, 'examples'))):
        p, _ = core.carica_file(os.path.join(base, 'examples', f), c)
        assert p.elementi and all(e.prefix for e in p.elementi)
    sim, _ = core.carica_file(c.percorso(c.dataset_simulazione), c)
    assert len(sim.elementi) > 60


def test_righe_tabella():
    c = cfg()
    p = pt_rel()
    p.aggiungi(['C'])
    r = p.righe(c)
    assert r[2][-1] == 'to define' and r[0][2] == ''
    p.trova('A').sp = 1.0
    assert p.righe(c)[0][2] == '3.000'
    assert len(r[0]) == len(core.Pretune.COLONNE)


def test_relativo_oltre_n_step():
    c = cfg(limiti=[{'pattern': 'A', 'max': 13.0}])
    p = pt_rel()                                  # A +2, B -1 in 4 step
    p.arma({'A': 10.0, 'B': 5.0}, c)
    assert p.k_ammesso(6) and p.k_ammesso(-2)
    assert p.valori_step(6) == {'A': 13.0, 'B': 3.5}
    assert p.valori_step(-2) == {'A': 9.0, 'B': 5.5}
    assert p.oltre(6) and not p.oltre(4)
    assert not p.verifica_step(6, c)
    assert 'maximum' in p.verifica_step(7, c)[0]  # 13.5 > 13


def test_assoluto_non_va_oltre():
    p = core.Pretune(n_step=2)
    p.aggiungi(['A'])
    p.imposta_finale(['A'], 4.0)
    p.arma({'A': 0.0}, cfg())
    assert not p.k_ammesso(3) and not p.k_ammesso(-1)
    with pytest.raises(core.PretuneError):
        p.valori_step(3)


def test_installation_paths():
    base = os.path.dirname(QUI)
    config = core.Config.carica(os.path.join(base, 'pretune_config.yaml'))
    assert os.path.isfile(os.path.join(base, config.scripts_epik8s, 'epik8sutil.py'))
    assert config.scripts_epik8s == core.Config.DEFAULT['scripts_epik8s']
    assert config.conffile == core.Config.DEFAULT['conffile']
    assert os.path.normpath(os.path.join(base, config.conffile)) == DEPLOY

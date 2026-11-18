# -*- coding: utf-8 -*-
"""
pretune_core - logica della finestra Pretune (progetto REDD)
=============================================================

Modulo SENZA dipendenze da Phoebus: viene importato dagli script Jython del
display (pt_*.py) e puo' essere provato con un normale Python 3 (tests/).
Il codice e' compatibile con Jython 2.7 (niente f-string, niente librerie
esterne: il sottoinsieme di YAML necessario e' letto da un parser interno).

Concetti
--------
* Un PRETUNE porta un gruppo di elementi (alimentatori) dal set attuale a un
  set di arrivo in N step lineari.
    - ASSOLUTO: per ogni elemento e' dato il valore FINALE;
                valore(k) = start + (finale - start) * k / N
    - RELATIVO: per ogni elemento e' data la VARIAZIONE (delta);
                valore(k) = start + delta * k / N
  "start" e' il setpoint letto al momento dell'ARMO (cattura del set attuale).
  Il tipo e' dedotto da come il dataset e' definito: valori finali -> assoluto,
  variazioni -> relativo. Mescolare le due cose non e' permesso.
* Per k = N il valore scritto e' esattamente il finale (nessun errore di
  arrotondamento accumulato).

Formato dei file (YAML, sottoinsieme)
-------------------------------------
    formato: pretune-redd/1
    tipo: relativo            # assoluto | relativo
    descrizione: "..."
    autore: "..."
    creato: "2026-11-17T15:30:00"
    n_step: 10
    unita: A
    elementi:
      - {nome: "QUATM001", delta: 2.5}
      - {nome: "QUATM002", delta: -1.0}

Per scrivere a mano sono accettate anche la forma a blocchi
(- nome: X / delta: 1.0) e la forma compatta "elementi: {QUATM001: 2.5}".
Ogni elemento puo' avere anche "prefix" (il P delle PV, es. ACC:MAG:DANFYSIK).
Sono accettati anche, come pretune ASSOLUTI:
  * i CSV di restore "Name,Prefix,Current,State" (unimag-opi / test-mag);
  * i dataset di macchina "<nome> <corrente> <polarita'> <stato>" (.dat, ...).

Elenco degli elementi: dalla configurazione di deployment epik8s
(deploy/values*.yaml, sezione epicsConfiguration.iocs, devgroup "mag"),
con la stessa logica di epik8sutil.conf_to_dev (prefisso, nome, zone,
facility); dalla sezione "ps" vengono anche i limiti di corrente e la
polarita' (alimentatori unipolari: comando >= 0).
"""
from __future__ import division, print_function, unicode_literals

import io
import os
import re
import math
import fnmatch
import datetime
from collections import OrderedDict

try:                                    # Jython 2.7 / Python 2
    string_types = (basestring,)        # noqa: F821
    text_type = unicode                 # noqa: F821
except NameError:                       # Python 3
    string_types = (str,)
    text_type = str

ASSOLUTO = 'absolute'
RELATIVO = 'relative'
MISTO = 'mixed'
FORMATO = 'pretune-redd/1'


class PretuneError(Exception):
    """Errore 'operativo' da mostrare all'operatore (non un bug)."""


def _t(x):
    """Converte in testo (unicode in Jython)."""
    if isinstance(x, string_types):
        return x if isinstance(x, text_type) else x.decode('utf-8', 'replace')
    return text_type(x)


def _elenco(nomi, n=6):
    nomi = list(nomi)
    s = ', '.join(nomi[:n])
    if len(nomi) > n:
        s += ' ... (+%d)' % (len(nomi) - n)
    return s


# =============================================================================
# Mini parser YAML (sottoinsieme: mappe/liste a blocchi, flow [..] {..},
# scalari plain/quotati, commenti, scalari multilinea | e >)
# =============================================================================
_INT = re.compile(r'^[-+]?\d+$')
_FLOAT = re.compile(r'^[-+]?(\d+\.\d*|\.\d+|\d+)([eE][-+]?\d+)?$')
_BLOCK_SCALARS = ('|', '|-', '|+', '>', '>-', '>+')


def _strip_comment(line):
    out = []
    q = None
    prev = ' '
    i = 0
    n = len(line)
    while i < n:
        c = line[i]
        if q:
            if q == '"' and c == '\\':
                out.append(line[i:i + 2])
                prev = line[i + 1] if i + 1 < n else c
                i += 2
                continue
            if c == q:
                if q == "'" and i + 1 < n and line[i + 1] == "'":
                    out.append("''")
                    i += 2
                    continue
                q = None
        else:
            if c in '\'"' and prev in ' \t[{,:-':
                q = c
            elif c == '#' and prev in ' \t':
                break
        out.append(c)
        prev = c
        i += 1
    return ''.join(out).rstrip()


def _dq(t):
    if len(t) < 2 or t[-1] != '"':
        raise PretuneError('unterminated double-quoted string: %s' % t)
    s = t[1:-1]
    out = []
    i = 0
    esc = {'n': '\n', 't': '\t', '"': '"', '\\': '\\', '/': '/', 'r': '\r', '0': '\0'}
    while i < len(s):
        c = s[i]
        if c == '\\' and i + 1 < len(s):
            d = s[i + 1]
            if d in esc:
                out.append(esc[d])
                i += 2
                continue
            if d == 'u' and i + 6 <= len(s):
                out.append(_unichr(int(s[i + 2:i + 6], 16)))
                i += 6
                continue
        out.append(c)
        i += 1
    return ''.join(out)


def _unichr(n):
    try:
        return unichr(n)                # noqa: F821
    except NameError:
        return chr(n)


def _scalar(tok):
    t = tok.strip()
    if t == '':
        return None
    if t[0] == '"':
        return _dq(t)
    if t[0] == "'":
        if len(t) < 2 or t[-1] != "'":
            raise PretuneError('unterminated single-quoted string: %s' % t)
        return t[1:-1].replace("''", "'")
    low = t.lower()
    if low in ('null', '~'):
        return None
    if low == 'true':
        return True
    if low == 'false':
        return False
    if _INT.match(t):
        return int(t)
    if _FLOAT.match(t):
        return float(t)
    if low in ('.inf', '+.inf'):
        return float('inf')
    if low == '-.inf':
        return float('-inf')
    if low == '.nan':
        return float('nan')
    return t


def _split_key(s):
    """'chiave: valore' -> (chiave, valore); None se la riga non e' una coppia."""
    q = None
    for i, c in enumerate(s):
        if q:
            if c == q:
                q = None
            continue
        if c in '"\'' and i == 0:
            q = c
        elif c == ':' and (i + 1 == len(s) or s[i + 1] in ' \t'):
            k = s[:i].strip()
            if not k:
                return None
            return k, s[i + 1:].strip()
        elif c in '[{' and i == 0:
            return None
    return None


class _Flow(object):
    def __init__(self, s, riga):
        self.s = s
        self.i = 0
        self.riga = riga

    def err(self, msg):
        return PretuneError('line %s: %s in "%s"' % (self.riga, msg, self.s))

    def ws(self):
        while self.i < len(self.s) and self.s[self.i] in ' \t':
            self.i += 1

    def peek(self):
        return self.s[self.i] if self.i < len(self.s) else ''

    def value(self):
        self.ws()
        c = self.peek()
        if c == '[':
            return self.seq()
        if c == '{':
            return self.map()
        return _scalar(self.token())

    def token(self):
        self.ws()
        s = self.s
        i = self.i
        if i < len(s) and s[i] in '"\'':
            q = s[i]
            j = i + 1
            while j < len(s):
                if q == '"' and s[j] == '\\':
                    j += 2
                    continue
                if s[j] == q:
                    if q == "'" and j + 1 < len(s) and s[j + 1] == "'":
                        j += 2
                        continue
                    break
                j += 1
            if j >= len(s):
                raise self.err('unterminated quotes')
            self.i = j + 1
            return s[i:j + 1]
        j = i
        while j < len(s) and s[j] not in ',]}' and not (
                s[j] == ':' and (j + 1 == len(s) or s[j + 1] in ' \t,]}')):
            j += 1
        self.i = j
        return s[i:j].strip()

    def seq(self):
        self.i += 1
        out = []
        while True:
            self.ws()
            if self.peek() == ']':
                self.i += 1
                return out
            out.append(self.value())
            self.ws()
            c = self.peek()
            if c == ',':
                self.i += 1
            elif c == ']':
                self.i += 1
                return out
            else:
                raise self.err('expected "," or "]"')

    def map(self):
        self.i += 1
        out = OrderedDict()
        while True:
            self.ws()
            if self.peek() == '}':
                self.i += 1
                return out
            k = _scalar(self.token())
            self.ws()
            if self.peek() != ':':
                raise self.err('expected ":" after key %r' % (k,))
            self.i += 1
            out[k] = self.value()
            self.ws()
            c = self.peek()
            if c == ',':
                self.i += 1
            elif c == '}':
                self.i += 1
                return out
            else:
                raise self.err('expected "," or "}"')


def _inline(v, riga):
    if v[:1] in ('[', '{'):
        f = _Flow(v, riga)
        val = f.value()
        f.ws()
        if f.i != len(v):
            raise f.err('unexpected text after the end')
        return val
    return _scalar(v)


def _is_item(s):
    return s == '-' or s.startswith('- ')


def _block(L, i, ind):
    if _is_item(L[i][1]):
        return _seq(L, i, ind)
    return _map(L, i, ind)


def _block_scalar(L, i, ind, stile):
    parti = []
    while i < len(L) and L[i][0] > ind:
        parti.append(L[i][1])
        i += 1
    sep = '\n' if stile.startswith('|') else ' '
    return sep.join(parti), i


def _map(L, i, ind):
    out = OrderedDict()
    while i < len(L) and L[i][0] == ind and not _is_item(L[i][1]):
        s, n = L[i][1], L[i][2]
        kv = _split_key(s)
        if kv is None:
            raise PretuneError('line %d: expected "key: value", found "%s"' % (n, s))
        k, v = kv
        k = _scalar(k)
        i += 1
        if v == '':
            if i < len(L) and L[i][0] > ind:
                val, i = _block(L, i, L[i][0])
            elif i < len(L) and L[i][0] == ind and _is_item(L[i][1]):
                val, i = _seq(L, i, ind)
            else:
                val = None
        elif v in _BLOCK_SCALARS:
            val, i = _block_scalar(L, i, ind, v)
        else:
            val = _inline(v, n)
        out[k] = val
    if i < len(L) and L[i][0] > ind:
        raise PretuneError('line %d: unexpected indentation' % L[i][2])
    return out, i


def _seq(L, i, ind):
    out = []
    while i < len(L) and L[i][0] == ind and _is_item(L[i][1]):
        s, n = L[i][1], L[i][2]
        rest = s[1:].strip()
        if rest == '':
            i += 1
            if i < len(L) and L[i][0] > ind:
                val, i = _block(L, i, L[i][0])
            else:
                val = None
        elif rest[0] in '[{' or _split_key(rest) is None:
            val = _inline(rest, n)
            i += 1
        else:
            sub = ind + (len(s) - len(rest))
            L[i] = [sub, rest, n]
            val, i = _map(L, i, sub)
        out.append(val)
    return out, i


def yaml_load(text):
    """Legge il sottoinsieme YAML usato dai file di pretune e di configurazione."""
    text = _t(text)
    if text.startswith('\ufeff'):
        text = text[1:]
    L = []
    for n, raw in enumerate(text.splitlines(), 1):
        if raw.strip() in ('---', '...'):
            continue
        s = _strip_comment(raw.replace('\t', '    '))
        if not s.strip():
            continue
        L.append([len(s) - len(s.lstrip(' ')), s.strip(), n])
    if not L:
        return None
    val, i = _block(L, 0, L[0][0])
    if i < len(L):
        raise PretuneError('line %d: unrecognized structure' % L[i][2])
    return val


def _q(s):
    """Stringa YAML tra doppi apici."""
    s = _t(s if s is not None else '')
    s = s.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n').replace('\t', '\\t')
    return '"%s"' % s


def _num(x):
    """Numero in forma leggibile anche come float da PyYAML (YAML 1.1)."""
    x = float(x)
    if x != x or x in (float('inf'), float('-inf')):
        raise PretuneError('non-finite value: %r' % x)
    s = '%.12g' % x
    if 'e' in s or 'E' in s:
        m, e = s.lower().split('e')
        if '.' not in m:
            m += '.0'
        if e[0] not in '+-':
            e = '+' + e
        return '%se%s' % (m, e)
    if '.' not in s:
        s += '.0'
    return s


def leggi_testo(path):
    with io.open(path, 'r', encoding='utf-8', errors='replace') as f:
        return f.read()


def scrivi_testo(path, testo):
    d = os.path.dirname(path)
    if d and not os.path.isdir(d):
        os.makedirs(d)
    tmp = path + '.tmp'
    with io.open(tmp, 'w', encoding='utf-8') as f:
        f.write(_t(testo))
    if os.path.exists(path):
        os.remove(path)
    os.rename(tmp, path)


def _numero(x, cosa):
    if isinstance(x, bool) or x is None:
        raise PretuneError('%s: numeric value expected, found %r' % (cosa, x))
    try:
        v = float(x)
    except (TypeError, ValueError):
        raise PretuneError('%s: numeric value expected, found %r' % (cosa, x))
    if v != v or v in (float('inf'), float('-inf')):
        raise PretuneError('%s: non-finite value' % cosa)
    return v


# =============================================================================
# Configurazione
# =============================================================================
class Config(object):
    DEFAULT = OrderedDict([
        ('simulazione', True),
        ('conffile', '../../../../deploy/values.yaml'),
        ('facility', 'REDD'),
        ('gruppo', 'mag'),
        ('scripts_epik8s', '../../Scripts'),
        ('pv_setpoint', '{prefix}:{nome}:CURRENT_SP'),
        ('pv_readback', '{prefix}:{nome}:CURRENT_RB'),
        ('pv_stato', '{prefix}:{nome}:STATE_RB'),
        ('pv_setpoint_sim', 'loc://pretune_sim:{prefix}:{nome_pv}'),
        ('pv_readback_sim', 'loc://pretune_sim:{prefix}:{nome_pv}'),
        ('richiedi_stato_on', True),
        ('limiti_da_configurazione', True),
        ('elenco_magneti', []),
        ('dataset_simulazione', None),
        ('cartella_pretune', '${OPIDATA}/redd-pretune'),
        ('registro', '${OPIDATA}/redd-pretune/pretune_registro.log'),
        ('n_step_default', 10),
        ('ritardo_default_s', 2.0),
        ('tolleranza_coerenza', 0.05),
        ('attendi_readback', True),
        ('tolleranza_readback', 0.2),
        ('timeout_readback_s', 15.0),
        ('timeout_pv_ms', 2000),
        ('formato_numeri', '%.3f'),
        ('dataset_macchina_valore', 'corrente_firmata'),
        ('max_risultati', 500),
        ('limiti', []),
    ])

    # chiave del file di configurazione (inglese) -> nome interno
    CHIAVI = OrderedDict([
        ('simulation', 'simulazione'), ('conffile', 'conffile'), ('facility', 'facility'),
        ('group', 'gruppo'), ('epik8s_scripts', 'scripts_epik8s'),
        ('pv_setpoint', 'pv_setpoint'), ('pv_readback', 'pv_readback'), ('pv_state', 'pv_stato'),
        ('pv_setpoint_sim', 'pv_setpoint_sim'), ('pv_readback_sim', 'pv_readback_sim'),
        ('require_state_on', 'richiedi_stato_on'), ('limits_from_configuration', 'limiti_da_configurazione'),
        ('extra_element_lists', 'elenco_magneti'), ('simulation_dataset', 'dataset_simulazione'),
        ('pretune_dir', 'cartella_pretune'), ('log_file', 'registro'),
        ('default_steps', 'n_step_default'), ('default_delay_s', 'ritardo_default_s'),
        ('consistency_tolerance', 'tolleranza_coerenza'), ('wait_readback', 'attendi_readback'),
        ('readback_tolerance', 'tolleranza_readback'), ('readback_timeout_s', 'timeout_readback_s'),
        ('pv_timeout_ms', 'timeout_pv_ms'), ('number_format', 'formato_numeri'),
        ('dat_current', 'dataset_macchina_valore'), ('max_results', 'max_risultati'),
        ('limits', 'limiti'),
    ])
    VALORI_DAT = {'signed': 'corrente_firmata', 'as_is': 'corrente'}

    def __init__(self, dati=None, base_dir='.', path=None):
        d = OrderedDict(self.DEFAULT)
        interni = set(self.CHIAVI.values())
        if dati:
            if not isinstance(dati, dict):
                raise PretuneError('configuration: a "key: value" mapping is expected')
            for k, v in dati.items():
                k = self.CHIAVI.get(k, k)
                if k not in d or k not in interni:
                    raise PretuneError('configuration: unknown key "%s"' % k)
                d[k] = v
        self.d = d
        self.base_dir = base_dir
        self.path = path
        if d['elenco_magneti'] is None:
            d['elenco_magneti'] = []
        if isinstance(d['elenco_magneti'], string_types):
            d['elenco_magneti'] = [d['elenco_magneti']]
        self.regole_extra = {}          # nome -> [regola] (limiti dalla configurazione epik8s)
        if d['limiti'] is None:
            d['limiti'] = []
        regole = []
        for j, r in enumerate(d['limiti']):
            if not isinstance(r, dict) or 'pattern' not in r:
                raise PretuneError('configuration: limits[%d] needs at least "pattern"' % j)
            r = dict(r)
            if 'max_step' in r:
                r['max_passo'] = r.pop('max_step')
            for k in r:
                if k not in ('pattern', 'min', 'max', 'max_passo'):
                    raise PretuneError('configuration: limits[%d]: unknown key "%s"' % (j, k))
            regole.append(r)
        d['limiti'] = regole
        d['dataset_macchina_valore'] = self.VALORI_DAT.get(d['dataset_macchina_valore'],
                                                           d['dataset_macchina_valore'])
        if d['dataset_macchina_valore'] not in ('corrente', 'corrente_firmata'):
            raise PretuneError('configuration: dat_current = signed | as_is')
        if int(d['n_step_default']) < 1:
            raise PretuneError('configuration: default_steps >= 1')

    @classmethod
    def carica(cls, path):
        if not os.path.isfile(path):
            raise PretuneError('configuration file not found: %s' % path)
        return cls(yaml_load(leggi_testo(path)), os.path.dirname(os.path.abspath(path)), path)

    def __getattr__(self, k):
        d = self.__dict__.get('d')
        if d is not None and k in d:
            return d[k]
        raise AttributeError(k)

    def percorso(self, p):
        """Percorso assoluto: espande ~ e le variabili d'ambiente (${OPIDATA}, ...);
        una variabile non definita fa ripiegare sulla cartella home."""
        if p is None or p == '':
            return None
        p = os.path.expandvars(os.path.expanduser(_t(p)))
        if '$' in p:
            p = re.sub(r'\$\{?[A-Za-z_][A-Za-z0-9_]*\}?', os.path.expanduser('~'), p, count=1)
        return p if os.path.isabs(p) else os.path.normpath(os.path.join(self.base_dir, p))

    @staticmethod
    def nome_pv(nome):
        """Nome utilizzabile in una PV loc:// (stessi caratteri ammessi da epik8sutil.loc_safe)."""
        return re.sub(r'[^-A-Za-z0-9:_]', '_', nome)

    def _pv(self, tpl, nome, prefix):
        prefix = _t(prefix or '')
        tpl = _t(tpl)
        if not prefix:
            tpl = tpl.replace('{prefix}:', '').replace('{prefix}', '')
        return tpl.replace('{nome}', _t(nome)).replace('{nome_pv}', self.nome_pv(_t(nome))) \
                  .replace('{prefix}', prefix)

    def pv_sp(self, nome, prefix=''):
        return self._pv(self.pv_setpoint_sim if self.simulazione else self.pv_setpoint, nome, prefix)

    def pv_rb(self, nome, prefix=''):
        return self._pv(self.pv_readback_sim if self.simulazione else self.pv_readback, nome, prefix)

    def pv_st(self, nome, prefix=''):
        return self._pv(self.pv_stato, nome, prefix)

    def regole(self, nome):
        u = nome.upper()
        return ([r for r in self.limiti if fnmatch.fnmatchcase(u, _t(r['pattern']).upper())] +
                list(self.regole_extra.get(nome, [])))

    def fmt(self, v):
        if v is None:
            return ''
        try:
            return self.formato_numeri % v
        except (TypeError, ValueError):
            return '%g' % v


# =============================================================================
# Elenco degli elementi ricercabili
# =============================================================================
def _e_numero(s):
    try:
        float(s.replace(',', '.'))
        return True
    except ValueError:
        return False


def carica_elenco(paths):
    """Righe '<NOME> [descrizione]'; i dataset di macchina sono accettati
    (seconda colonna numerica = niente descrizione). Restituisce
    OrderedDict nome -> descrizione, senza duplicati."""
    out = OrderedDict()
    mancanti = []
    for p in paths:
        if not p or not os.path.isfile(p):
            mancanti.append(p)
            continue
        for raw in leggi_testo(p).splitlines():
            s = raw.strip()
            if not s or s[0] in '#!' or s.startswith('//'):
                continue
            tok = s.split(None, 1)
            nome = tok[0]
            descr = ''
            if len(tok) > 1:
                resto = tok[1].strip()
                if not _e_numero(resto.split()[0]):
                    descr = resto
            if nome not in out:
                out[nome] = descr
            elif descr and not out[nome]:
                out[nome] = descr
    return out, mancanti


# -----------------------------------------------------------------------------
# Dispositivi dalla configurazione di deployment epik8s (deploy/values*.yaml)
# -----------------------------------------------------------------------------
def _get(m, k, default=None):
    """get() che funziona con dict Python e con mappe Java (snakeyaml, in Jython)."""
    try:
        v = m.get(k)
    except Exception:
        return default
    return default if v is None else v


def _lista(x):
    if x is None:
        return []
    if isinstance(x, string_types):
        return [x]
    try:
        return list(x)
    except TypeError:
        return [x]


def _famiglia(nome):
    """Stessa classificazione di epik8sutil.conf_to_dev per devgroup mag."""
    for f, chiavi in (('COR', ('HCV', 'HCOR', 'VCOR', 'HCR', 'VCR', 'CHH', 'CVV')),
                      ('QUA', ('QUA', 'QUAD', 'QSK')),
                      ('DIP', ('DIP', 'DPL', 'DHS', 'DHR', 'DHP', 'DVR', 'DHY', 'SPT')),
                      ('SOL', ('SOL',)), ('SEX', ('SEX', 'SXP')), ('UFS', ('UFS',))):
        if any(c in nome for c in chiavi):
            return f
    return ''


def dispositivi_da_conf(iocs, gruppo='mag', facility='ALL', facility_globale='ALL'):
    """Elenco dei dispositivi (in ordine di geo) dalla lista di IOC della
    configurazione epik8s, come epik8sutil.conf_to_dev:
      nome = R (iocroot:name), prefix = P (iocprefix o prefix del dispositivo).
    Restituisce dict con: nome, prefix, zona, func, tipo, facility, max, unipolare, segno, magneti."""
    out = []
    fsel = _t(facility or 'ALL').strip().upper()
    for ioc in iocs or []:
        if ioc is None or str(_get(ioc, 'disable', False)).lower() == 'true':
            continue
        if _get(ioc, 'devgroup', '') != gruppo or not _get(ioc, 'iocprefix', ''):
            continue
        ioc_fac = _get(ioc, 'facilities', _get(ioc, 'facility', facility_globale))
        ioc_ps = _get(ioc, 'ps', {})
        for dev in _lista(_get(ioc, 'devices', [])):
            nome = _get(dev, 'name')
            if not nome:
                continue
            nome = _t(nome)
            radice = _get(ioc, 'iocroot', '')
            r = nome if not radice else '%s:%s' % (radice, nome)
            zone = [_t(z) for z in _lista(_get(dev, 'zones') or _get(ioc, 'zones', 'ALL'))]
            fac = [_t(f).strip() for f in _lista(_get(dev, 'facilities', _get(dev, 'facility', ioc_fac)))]
            if fsel != 'ALL' and fsel not in [f.upper() for f in fac]:
                continue
            ps = _get(dev, 'ps') or ioc_ps or {}
            cur = _get(ps, 'current', {}) or {}
            pol = _get(ps, 'polarity', {}) or {}
            mx = _get(cur, 'max')
            try:
                mx = float(mx) if mx is not None else None
            except (TypeError, ValueError):
                mx = None
            modo = _t(_get(pol, 'mode', '') or '').lower()
            out.append({
                'nome': r,
                'prefix': _t(_get(dev, 'prefix', _get(ioc, 'iocprefix'))),
                'zona': ','.join(zone),
                'func': _t(_get(dev, 'devfunc', _get(ioc, 'devfunc', '')) or _famiglia(nome)),
                'tipo': _t(_get(dev, 'devtype', _get(ioc, 'devtype', '')) or ''),
                'facility': ','.join(fac),
                'max': mx,
                'unipolare': modo == 'unipolar',
                'segno': _t(_get(pol, 'sign', '') or ''),
                'magneti': [_t(m) for m in _lista(_get(dev, 'magnets', []))],
                'geo': _get(dev, 'geo'),
            })
    def chiave(d):
        try:
            return (d['geo'] is None, float(d['geo']) if d['geo'] is not None else 0.0)
        except (TypeError, ValueError):
            return (True, 0.0)
    out.sort(key=chiave)
    return out


def descrizione_dispositivo(d):
    s = '%s  %s  %s' % (d.get('zona', ''), d.get('func', ''), d.get('prefix', ''))
    if d.get('magneti'):
        s += '  [' + ' '.join(d['magneti']) + ']'
    return s.strip()


def regole_da_dispositivo(d):
    """Limiti dalla sezione ps: unipolare -> [0, max], altrimenti [-max, max]."""
    if d.get('max') is None:
        return []
    mx = abs(float(d['max']))
    return [{'pattern': 'ps:' + d['nome'], 'min': 0.0 if d.get('unipolare') else -mx, 'max': mx}]


def normalizza_nome(nome, elenco):
    """Nome di un dataset -> nome dell'elenco: identico, oppure con '*' -> '-'
    (DHSA*001 dei dataset storici = DHSA-001 della configurazione)."""
    if nome in elenco:
        return nome
    alt = nome.replace('*', '-')
    if alt in elenco:
        return alt
    up = dict((n.upper(), n) for n in elenco)
    return up.get(nome.upper(), up.get(alt.upper()))


def cerca(elenco, testo, limite=None):
    """Ricerca case-insensitive. Piu' termini (spazi o virgole) = unione.
    Termine con * ? [..] = jolly (fnmatch) sul nome intero; 're:<regex>' =
    espressione regolare; altrimenti sottostringa del nome o della
    descrizione. Testo vuoto = tutti."""
    testo = _t(testo or '').strip()
    nomi = list(elenco.keys())
    if not testo:
        res = nomi
    else:
        if testo.lower().startswith('re:'):
            try:
                rx = re.compile(testo[3:].strip(), re.IGNORECASE)
            except re.error as e:
                raise PretuneError('invalid regular expression: %s' % e)
            res = [n for n in nomi if rx.search(n) or rx.search(elenco[n] or '')]
        else:
            termini = [t for t in re.split(r'[\s,;]+', testo.upper()) if t]
            res = []
            for n in nomi:
                u = n.upper()
                du = (elenco[n] or '').upper()
                for t in termini:
                    if '*' in t or '?' in t or '[' in t:
                        if u == t or fnmatch.fnmatchcase(u, t):
                            break
                    elif t in u or t in du:
                        break
                else:
                    continue
                res.append(n)
    if limite:
        res = res[:int(limite)]
    return res


# =============================================================================
# Pretune
# =============================================================================
class Elemento(object):
    def __init__(self, nome, descrizione='', prefix=None):
        self.nome = _t(nome)
        self.descrizione = _t(descrizione or '')
        self.prefix = _t(prefix) if prefix else None     # P delle PV (configurazione epik8s)
        self.finale = None      # assoluto
        self.delta = None       # relativo
        self.start = None       # setpoint catturato all'armo
        self.sp = None          # ultima lettura del setpoint
        self.rb = None          # ultima lettura del readback


class Pretune(object):
    def __init__(self, n_step=10):
        self.elementi = []
        self.n_step = int(n_step)
        self.descrizione = ''
        self.autore = ''
        self.creato = None
        self.file = None            # file YAML di riferimento per "Salva"
        self.origine = None         # file da cui e' stato caricato (anche .dat)
        self.armato = False
        self.k = 0
        self._firma_salvata = self.firma()

    # ------------------------------------------------------------- stato
    def nomi(self):
        return [e.nome for e in self.elementi]

    def trova(self, nome):
        for e in self.elementi:
            if e.nome == nome:
                return e
        return None

    @property
    def tipo(self):
        f = any(e.finale is not None for e in self.elementi)
        d = any(e.delta is not None for e in self.elementi)
        if f and d:
            return MISTO
        if f:
            return ASSOLUTO
        if d:
            return RELATIVO
        return None

    def firma(self):
        return (self.descrizione, self.n_step,
                tuple((e.nome, e.finale, e.delta) for e in self.elementi))

    @property
    def modificato(self):
        return self.firma() != self._firma_salvata

    def segna_salvato(self):
        self._firma_salvata = self.firma()

    def _non_armato(self):
        if self.armato:
            raise PretuneError('Pretune is armed: disarm it before changing the dataset.')

    def _sel(self, nomi):
        nomi = list(nomi) if nomi else self.nomi()
        manc = [n for n in nomi if self.trova(n) is None]
        if manc:
            raise PretuneError('elements not in the dataset: %s' % _elenco(manc))
        return nomi

    # ------------------------------------------------------- definizione
    def aggiungi(self, nomi, descrizioni=None, prefissi=None):
        self._non_armato()
        descrizioni = descrizioni or {}
        prefissi = prefissi or {}
        n = 0
        for nome in nomi:
            nome = _t(nome)
            if self.trova(nome) is None:
                self.elementi.append(Elemento(nome, descrizioni.get(nome, ''), prefissi.get(nome)))
                n += 1
        return n

    def rimuovi(self, nomi):
        self._non_armato()
        nomi = set(nomi)
        prima = len(self.elementi)
        self.elementi = [e for e in self.elementi if e.nome not in nomi]
        return prima - len(self.elementi)

    def imposta_finale(self, nomi, valore):
        self._non_armato()
        v = _numero(valore, 'final value')
        nomi = self._sel(nomi)
        rel = [e.nome for e in self.elementi if e.delta is not None and e.nome not in nomi]
        if rel:
            raise PretuneError(
                'The dataset is RELATIVE (deltas defined for %s): final values and deltas '
                'cannot be mixed. Clear the deltas first.' % _elenco(rel))
        for n in nomi:
            e = self.trova(n)
            e.finale, e.delta = v, None
        return len(nomi)

    def imposta_delta(self, nomi, valore):
        self._non_armato()
        v = _numero(valore, 'delta')
        nomi = self._sel(nomi)
        ass = [e.nome for e in self.elementi if e.finale is not None and e.nome not in nomi]
        if ass:
            raise PretuneError(
                'The dataset is ABSOLUTE (final values defined for %s): final values and deltas '
                'cannot be mixed. Clear the final values first.' % _elenco(ass))
        for n in nomi:
            e = self.trova(n)
            e.delta, e.finale = v, None
        return len(nomi)

    def finale_da_attuale(self, nomi):
        """Valore finale = setpoint letto (punto di partenza per un assoluto)."""
        nomi = self._sel(nomi)
        senza = [n for n in nomi if self.trova(n).sp is None]
        if senza:
            raise PretuneError('setpoint not read for: %s (press "Read values")' % _elenco(senza))
        rel = [e.nome for e in self.elementi if e.delta is not None and e.nome not in nomi]
        if rel:
            raise PretuneError('The dataset is RELATIVE: clear the deltas of %s first' % _elenco(rel))
        self._non_armato()
        for n in nomi:
            e = self.trova(n)
            e.finale, e.delta = e.sp, None
        return len(nomi)

    def azzera(self, nomi):
        self._non_armato()
        nomi = self._sel(nomi)
        for n in nomi:
            e = self.trova(n)
            e.finale = e.delta = None
        return len(nomi)

    def imposta_n_step(self, n):
        try:
            n = int(round(float(n)))
        except (TypeError, ValueError):
            raise PretuneError('invalid number of steps: %r' % (n,))
        if n < 1:
            raise PretuneError('the number of steps must be >= 1')
        if n != self.n_step:
            self._non_armato()
            self.n_step = n

    # -------------------------------------------------------------- piano
    def base(self, e):
        """Punto di partenza: start se armato, altrimenti l'ultima lettura (anteprima)."""
        return e.start if self.armato else e.sp

    def finale_eff(self, e):
        if e.finale is not None:
            return e.finale
        if e.delta is not None:
            b = self.base(e)
            return None if b is None else b + e.delta
        return None

    def valore(self, e, k):
        """Valore allo step k. Per un RELATIVO k puo' uscire da 0..N: la stessa
        variazione per step continua a essere applicata (oltre il finale o
        prima dello start)."""
        b = self.base(e)
        f = self.finale_eff(e)
        if b is None or f is None:
            return None
        if k == 0:
            return b
        if k == self.n_step:
            return f
        if self.tipo != RELATIVO:
            k = min(max(k, 0), self.n_step)
            if k in (0, self.n_step):
                return b if k == 0 else f
        return b + (f - b) * k / self.n_step

    def k_ammesso(self, k):
        """ASSOLUTO: 0..N.  RELATIVO: qualsiasi step (i limiti sono verificati step per step)."""
        return self.tipo == RELATIVO or 0 <= k <= self.n_step

    def oltre(self, k=None):
        k = self.k if k is None else k
        return k < 0 or k > self.n_step

    def valori_step(self, k):
        if not self.armato:
            raise PretuneError('pretune not armed')
        if not self.k_ammesso(k):
            raise PretuneError('step %d outside 0..%d (absolute pretune)' % (k, self.n_step))
        return OrderedDict((e.nome, self.valore(e, k)) for e in self.elementi)

    def verifica_step(self, k, cfg):
        """Limiti min/max sui valori dello step k (necessario fuori da 0..N, dove
        la verifica fatta all'armo sugli estremi non basta)."""
        err = []
        for e in self.elementi:
            v = self.valore(e, k)
            if v is None:
                continue
            for r in cfg.regole(e.nome):
                lo, hi = r.get('min'), r.get('max')
                if lo is not None and v < float(lo) - 1e-12:
                    err.append('%s: %s < minimum %s (rule %s)' % (e.nome, cfg.fmt(v), cfg.fmt(float(lo)),
                                                                 r['pattern']))
                if hi is not None and v > float(hi) + 1e-12:
                    err.append('%s: %s > maximum %s (rule %s)' % (e.nome, cfg.fmt(v), cfg.fmt(float(hi)),
                                                                  r['pattern']))
        return err

    def verifica(self, cfg):
        """(errori, avvisi) calcolati sull'anteprima (base = ultima lettura o start)."""
        err, avv = [], []
        if not self.elementi:
            err.append('the dataset has no elements')
            return err, avv
        t = self.tipo
        if t == MISTO:
            err.append('the dataset mixes final values and deltas')
        senza = [e.nome for e in self.elementi if e.finale is None and e.delta is None]
        if senza:
            err.append('no final value/delta for: %s' % _elenco(senza))
        illeg = [e.nome for e in self.elementi if self.base(e) is None]
        if illeg:
            err.append('current setpoint not available for: %s' % _elenco(illeg))
        fermi = []
        for e in self.elementi:
            b, f = self.base(e), self.finale_eff(e)
            if b is None or f is None:
                continue
            if abs(f - b) < 1e-12:
                fermi.append(e.nome)
            for r in cfg.regole(e.nome):
                lo, hi = r.get('min'), r.get('max')
                for nome_v, v in (('current', b), ('final', f)):
                    if lo is not None and v < float(lo) - 1e-12:
                        err.append('%s: %s value %s < minimum %s (rule %s)'
                                   % (e.nome, nome_v, cfg.fmt(v), cfg.fmt(float(lo)), r['pattern']))
                    if hi is not None and v > float(hi) + 1e-12:
                        err.append('%s: %s value %s > maximum %s (rule %s)'
                                   % (e.nome, nome_v, cfg.fmt(v), cfg.fmt(float(hi)), r['pattern']))
                mp = r.get('max_passo')
                if mp is not None and float(mp) > 0:
                    passo = abs(f - b) / self.n_step
                    if passo > float(mp) + 1e-12:
                        nmin = int(math.ceil(abs(f - b) / float(mp) - 1e-9))
                        err.append('%s: change per step %s > max_step %s (rule %s): at least %d steps needed'
                                   % (e.nome, cfg.fmt(passo), cfg.fmt(float(mp)), r['pattern'], nmin))
        if fermi:
            avv.append('no change for: %s' % _elenco(fermi))
        return err, avv

    def n_step_minimo(self, cfg):
        n = 1
        for e in self.elementi:
            b, f = self.base(e), self.finale_eff(e)
            if b is None or f is None:
                continue
            for r in cfg.regole(e.nome):
                mp = r.get('max_passo')
                if mp is not None and float(mp) > 0:
                    n = max(n, int(math.ceil(abs(f - b) / float(mp) - 1e-9)))
        return n

    # ---------------------------------------------------------- esecuzione
    def arma(self, letture_sp, cfg):
        """Cattura il set attuale (letture_sp: nome -> setpoint) e verifica il piano."""
        self._non_armato()
        for e in self.elementi:
            e.sp = letture_sp.get(e.nome)
        err, avv = self.verifica(cfg)
        if err:
            raise PretuneError('Cannot arm the pretune:\n- ' + '\n- '.join(err))
        for e in self.elementi:
            e.start = e.sp
        self.armato = True
        self.k = 0
        return avv

    def disarma(self):
        self.armato = False
        self.k = 0
        for e in self.elementi:
            e.start = None

    def incoerenze(self, letture_sp, tol):
        """Elementi il cui setpoint attuale differisce dal valore atteso allo step k."""
        out = []
        for e in self.elementi:
            atteso = self.valore(e, self.k)
            letto = letture_sp.get(e.nome)
            if letto is None or atteso is None or abs(letto - atteso) > tol:
                out.append((e.nome, atteso, letto))
        return out

    def riepilogo(self, cfg):
        righe = []
        dmax = 0.0
        for e in self.elementi:
            b, f = self.base(e), self.finale_eff(e)
            if b is not None and f is not None:
                dmax = max(dmax, abs(f - b) / self.n_step)
        righe.append('Type: %s   elements: %d   steps: %d' % ((self.tipo or '-').upper(),
                                                            len(self.elementi), self.n_step))
        righe.append('Maximum change per step: %s' % cfg.fmt(dmax))
        return '\n'.join(righe)

    # ------------------------------------------------------------- tabella
    COLONNE = ['Element', 'Start / current', 'Final', '\u0394 total', '\u0394 / step',
               'Set at step k', 'SP read', 'RB read', 'Notes']

    def righe(self, cfg):
        f = cfg.fmt
        out = []
        for e in self.elementi:
            b, fin = self.base(e), self.finale_eff(e)
            dt = None if (b is None or fin is None) else fin - b
            ds = None if dt is None else dt / self.n_step
            kv = self.valore(e, self.k) if self.armato else None
            note = []
            if e.finale is None and e.delta is None:
                note.append('to define')
            elif e.delta is not None:
                note.append('rel %+g' % e.delta)
            if self.armato and e.sp is not None and kv is not None \
                    and abs(e.sp - kv) > cfg.tolleranza_coerenza:
                note.append('SP != expected')
            if e.sp is not None and e.rb is not None and abs(e.sp - e.rb) > cfg.tolleranza_readback:
                note.append('RB off')
            out.append([e.nome, f(b), f(fin), f(dt), f(ds), f(kv), f(e.sp), f(e.rb), ', '.join(note)])
        return out

    # ------------------------------------------------------- serializzazione
    def to_text(self):
        t = self.tipo
        if t not in (ASSOLUTO, RELATIVO):
            raise PretuneError('the dataset must be fully defined as absolute or relative '
                               'before it can be saved')
        senza = [e.nome for e in self.elementi if e.finale is None and e.delta is None]
        if senza:
            raise PretuneError('elements without a value: %s' % _elenco(senza))
        chiave = 'final' if t == ASSOLUTO else 'delta'
        r = ['# REDD pretune - written by the Pretune window (Phoebus)',
             '# type absolute: "final" = target value; type relative: "delta" = change',
             'format: %s' % FORMATO,
             'type: %s' % t,
             'description: %s' % _q(self.descrizione),
             'author: %s' % _q(self.autore),
             'created: %s' % _q(self.creato or ''),
             'steps: %d' % self.n_step,
             'unit: A',
             'elements:']
        for e in self.elementi:
            v = e.finale if t == ASSOLUTO else e.delta
            px = ', prefix: %s' % _q(e.prefix) if e.prefix else ''
            r.append('  - {name: %s%s, %s: %s}' % (_q(e.nome), px, chiave, _num(v)))
        return '\n'.join(r) + '\n'

    def salva(self, path, autore=''):
        if autore:
            self.autore = autore
        self.creato = datetime.datetime.now().strftime('%Y-%m-%dT%H:%M:%S')
        scrivi_testo(path, self.to_text())
        self.file = path
        self.origine = path
        self.segna_salvato()

    # chiavi italiane della prima versione del formato -> chiavi inglesi
    CHIAVI_IT = {'formato': 'format', 'tipo': 'type', 'descrizione': 'description', 'autore': 'author',
                 'creato': 'created', 'n_step': 'steps', 'unita': 'unit', 'elementi': 'elements'}
    CHIAVI_EL_IT = {'nome': 'name', 'finale': 'final', 'valore': 'value'}
    TIPI_IT = {'assoluto': ASSOLUTO, 'relativo': RELATIVO}

    @classmethod
    def da_dict(cls, d, n_step_default=10, descrizioni=None):
        if not isinstance(d, dict):
            raise PretuneError('pretune file: a mapping is expected at the top level')
        d = OrderedDict((cls.CHIAVI_IT.get(k, k), v) for k, v in d.items())
        noti = ('format', 'type', 'description', 'author', 'created', 'steps', 'unit', 'elements')
        ign = [k for k in d if k not in noti]
        if ign:
            raise PretuneError('pretune file: unknown keys: %s' % _elenco(ign))
        fmt = d.get('format')
        if fmt is not None and fmt != FORMATO:
            raise PretuneError('unsupported format: %s (expected %s)' % (fmt, FORMATO))
        tipo = cls.TIPI_IT.get(d.get('type'), d.get('type'))
        if tipo not in (ASSOLUTO, RELATIVO):
            raise PretuneError('"type" must be "absolute" or "relative" (found %r)' % (d.get('type'),))
        ns = d.get('steps')
        p = cls(n_step=n_step_default)
        p.imposta_n_step(n_step_default if ns is None else ns)
        p.descrizione = _t(d.get('description') or '')
        p.autore = _t(d.get('author') or '')
        p.creato = _t(d.get('created') or '') or None
        el = d.get('elements')
        if isinstance(el, dict):
            el = [{'name': k, 'value': v} for k, v in el.items()]
        if not isinstance(el, list) or not el:
            raise PretuneError('"elements" must be a non-empty list')
        descrizioni = descrizioni or {}
        chiave = 'final' if tipo == ASSOLUTO else 'delta'
        altra = 'delta' if tipo == ASSOLUTO else 'final'
        for j, x in enumerate(el):
            if isinstance(x, dict):
                x = dict((cls.CHIAVI_EL_IT.get(k, k), v) for k, v in x.items())
            if not isinstance(x, dict) or 'name' not in x:
                raise PretuneError('elements[%d]: expected {name: ..., %s: ...}' % (j, chiave))
            nome = _t(x['name'])
            if altra in x:
                raise PretuneError('elements[%d] (%s): "%s" not allowed in a %s pretune'
                                   % (j, nome, altra, tipo))
            extra = [k for k in x if k not in ('name', 'prefix', chiave, 'value')]
            if extra:
                raise PretuneError('elements[%d] (%s): unknown keys %s' % (j, nome, _elenco(extra)))
            if chiave in x:
                v = x[chiave]
            elif 'value' in x:
                v = x['value']
            else:
                raise PretuneError('elements[%d] (%s): missing "%s"' % (j, nome, chiave))
            v = _numero(v, '%s (%s)' % (nome, chiave))
            if p.trova(nome) is not None:
                raise PretuneError('duplicate element: %s' % nome)
            e = Elemento(nome, descrizioni.get(nome, ''), x.get('prefix'))
            if tipo == ASSOLUTO:
                e.finale = v
            else:
                e.delta = v
            p.elementi.append(e)
        p.segna_salvato()
        return p

    @classmethod
    def da_dataset_macchina(cls, testo, n_step, valore='corrente', descrizioni=None, nome_file=''):
        p = cls(n_step=n_step)
        descrizioni = descrizioni or {}
        scarti = []
        for n, raw in enumerate(_t(testo).splitlines(), 1):
            s = raw.strip()
            if not s or s[0] in '#!' or s.startswith('//'):
                continue
            tok = s.split()
            if len(tok) < 2 or not _e_numero(tok[1]):
                scarti.append(n)
                continue
            v = float(tok[1].replace(',', '.'))
            if valore == 'corrente_firmata' and len(tok) > 2 and tok[2] == '-':
                v = -abs(v)
            nome = _t(tok[0])
            if p.trova(nome) is not None:
                scarti.append(n)
                continue
            e = Elemento(nome, descrizioni.get(nome, ''))
            e.finale = v
            p.elementi.append(e)
        if not p.elementi:
            raise PretuneError('no valid "<name> <value> ..." line in the file')
        p.descrizione = 'From machine dataset %s' % nome_file
        p.segna_salvato()
        return p, scarti


    @classmethod
    def da_csv_restore(cls, testo, n_step, descrizioni=None, nome_file=''):
        """CSV di restore 'Name,Prefix,Current,State' (unimag-opi, test-mag/dataset).
        Le righe con stato diverso da ON sono ignorate: il pretune muove solo correnti."""
        righe = [r for r in _t(testo).splitlines() if r.strip() and not r.strip().startswith('#')]
        if not righe:
            raise PretuneError('empty CSV file')
        head = [h.strip().lower() for h in righe[0].split(',')]
        if 'name' not in head or 'current' not in head:
            raise PretuneError('CSV: expected header Name,Prefix,Current,State')
        p = cls(n_step=n_step)
        descrizioni = descrizioni or {}
        non_on = []
        for n, r in enumerate(righe[1:], 2):
            v = dict(zip(head, [x.strip() for x in r.split(',')]))
            nome = v.get('name')
            if not nome:
                continue
            stato = (v.get('state') or 'ON').upper()
            if stato != 'ON':
                non_on.append(nome)
                continue
            if p.trova(nome) is not None:
                raise PretuneError('CSV line %d: duplicate element %s' % (n, nome))
            e = Elemento(nome, descrizioni.get(nome, ''), v.get('prefix') or None)
            e.finale = _numero(v.get('current'), 'CSV line %d (%s)' % (n, nome))
            p.elementi.append(e)
        if not p.elementi:
            raise PretuneError('no row with state ON in the CSV')
        p.descrizione = 'From restore CSV %s' % nome_file
        p.segna_salvato()
        return p, non_on


def risolvi_nomi(p, elenco, info=None):
    """Allinea i nomi del pretune a quelli dell'elenco (QUAA*001 -> QUAA-001) e
    completa il prefisso dalla configurazione. Restituisce (rinominati, sconosciuti)."""
    info = info or {}
    rinominati, sconosciuti = [], []
    for e in p.elementi:
        n = normalizza_nome(e.nome, elenco)
        if n is None:
            sconosciuti.append(e.nome)
            continue
        if n != e.nome:
            if p.trova(n) is not None:
                raise PretuneError('%s and %s refer to the same element' % (e.nome, n))
            rinominati.append('%s -> %s' % (e.nome, n))
            e.nome = n
        d = info.get(n)
        if d is not None:
            if e.prefix and e.prefix != d['prefix']:
                raise PretuneError('%s: prefix %s in the file, %s in the configuration'
                                   % (n, e.prefix, d['prefix']))
            e.prefix = d['prefix']
            e.descrizione = e.descrizione or descrizione_dispositivo(d)
    return rinominati, sconosciuti


def modulo_per_unipolari(p, info):
    """Dataset importati (DAT/CSV): per gli alimentatori unipolari il comando e' il
    modulo della corrente (il segno e' fissato dalla polarita' dell'alimentatore)."""
    cambiati = []
    for e in p.elementi:
        d = info.get(e.nome)
        if d and d.get('unipolare') and e.finale is not None and e.finale < 0:
            e.finale = -e.finale
            cambiati.append(e.nome)
    if cambiati:
        p.segna_salvato()
    return cambiati


def carica_file(path, cfg, descrizioni=None):
    """Carica un pretune: YAML (.yaml/.yml), CSV di restore (.csv) o dataset di macchina (altro).
    Restituisce (pretune, avvisi)."""
    if not path:
        raise PretuneError('no file given')
    if not os.path.isfile(path):
        raise PretuneError('file not found: %s' % path)
    testo = leggi_testo(path)
    ext = os.path.splitext(path)[1].lower()
    avvisi = []
    if ext in ('.yaml', '.yml'):
        try:
            d = yaml_load(testo)
        except PretuneError as e:
            raise PretuneError('%s: %s' % (os.path.basename(path), e))
        p = Pretune.da_dict(d, cfg.n_step_default, descrizioni)
        p.file = path
    elif ext == '.csv':
        p, non_on = Pretune.da_csv_restore(testo, cfg.n_step_default, descrizioni, os.path.basename(path))
        if non_on:
            avvisi.append('rows not ON ignored (the pretune moves currents only): %s'
                          % _elenco(non_on, 10))
        avvisi.append('restore CSV loaded as an ABSOLUTE pretune; "Save" will ask for a new .yaml file')
        p.file = None
    else:
        p, scarti = Pretune.da_dataset_macchina(testo, cfg.n_step_default, cfg.dataset_macchina_valore,
                                                 descrizioni, os.path.basename(path))
        if scarti:
            avvisi.append('lines ignored: %s' % _elenco([str(x) for x in scarti], 10))
        avvisi.append('machine dataset loaded as an ABSOLUTE pretune; "Save" will ask for a new .yaml file')
        p.file = None
    p.origine = path
    return p, avvisi


def registra(path, testo):
    """Aggiunge una riga con data e ora al registro delle operazioni."""
    if not path:
        return
    try:
        d = os.path.dirname(path)
        if d and not os.path.isdir(d):
            os.makedirs(d)
        with io.open(path, 'a', encoding='utf-8') as f:
            f.write('%s  %s\n' % (datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'), _t(testo)))
    except (IOError, OSError):
        pass

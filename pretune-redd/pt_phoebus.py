# -*- coding: utf-8 -*-
"""
pt_phoebus - glue between pretune_core and the Phoebus display (pretune.bob)
===========================================================================

Every call to the Phoebus API (PVUtil, ScriptUtil, widget properties) is in
this file, so a different Phoebus behaviour only needs a fix here.

The window state (a Contesto object) is kept in the DisplayModel "user data":
each window instance has its own state, shared by the scripts pt_inputs.py,
pt_selection.py and pt_cmd.py.

Integration with epik8s-btf:
  * power supplies from the deployment configuration
    (epik8sutil.load_conf / conf_to_iocs, as in the unimag-opi windows);
  * PVs <P>:<R>:CURRENT_SP / CURRENT_RB / STATE_RB;
  * in machine mode steps are applied with magapply.apply (CURRENT_SP write and
    wait for CURRENT_RB within tolerance), the module used by the unimag-opi
    restore and pretune.

Runs in Jython 2.7 (the standard Phoebus scripting engine). Identifiers are in
Italian; operator-facing text is in English.
"""
from __future__ import division, print_function, unicode_literals

import os
import re
import sys
import math
import time
import threading
import traceback

from org.csstudio.display.builder.runtime.script import PVUtil, ScriptUtil
from org.csstudio.display.builder.model import DisplayModel
from org.csstudio.display.builder.model.properties import WidgetColor

import pretune_core as core

CHIAVE = 'redd.pretune.contesto'
_lock_creazione = threading.Lock()

# colori
C_ASS = WidgetColor(70, 130, 220)
C_REL = WidgetColor(150, 90, 200)
C_NO = WidgetColor(200, 200, 200)
C_ERR = WidgetColor(220, 60, 60)
C_SIM = WidgetColor(255, 170, 40)
C_MAC = WidgetColor(60, 170, 80)
C_ARM = WidgetColor(240, 200, 40)
C_OLTRE = WidgetColor(255, 140, 0)

# pulsanti attivi solo a pretune NON armato / armato
CMD_DEFINIZIONE = ['cmd_aggiungi_sel', 'cmd_aggiungi_tutti', 'cmd_imposta_finale', 'cmd_imposta_delta',
                   'cmd_finale_attuale', 'cmd_azzera', 'cmd_rimuovi', 'cmd_nuovo', 'cmd_carica', 'cmd_arma']
CMD_ESECUZIONE = ['cmd_disarma', 'cmd_step_avanti', 'cmd_step_indietro', 'cmd_esegui_fine',
                  'cmd_torna_inizio']


# ----------------------------------------------------------------------------
# utilita'
# ----------------------------------------------------------------------------
def macro(widget, nome):
    """Valore di una macro. Come in unimag-opi/scripts/OpenMagDataset.py si usa
    MacroHandler su getMacrosOrProperties(): DID e' una macro-proprieta' che
    getEffectiveMacros() non fornisce in modo affidabile."""
    try:
        from org.phoebus.framework.macros import MacroHandler
        v = '%s' % MacroHandler.replace(widget.getMacrosOrProperties(), '$(%s)' % nome)
        if v and '$(' not in v:
            return v
    except Exception:
        pass
    try:
        v = widget.getEffectiveMacros().getValue(nome)
        return None if v is None else '%s' % v
    except Exception:
        return None


def did_da_pv(pv):
    """$(DID) dal nome di una PV locale di ingresso: loc://pt_<campo>_<DID>[<tipo>][(init)]."""
    try:
        nome = pv.getName().split('<')[0].split('(')[0]
    except Exception:
        return None
    m = re.match(r'loc://pt_[a-z]+_(.+)$', nome)
    if m and '$' not in m.group(1):
        return m.group(1)
    return None


def cartella_display(widget):
    try:
        p = widget.getDisplayModel().getUserData(DisplayModel.USER_DATA_INPUT_FILE)
    except Exception:
        p = None
    if p:
        p = '%s' % p
        if p.startswith('file:'):
            p = p[5:]
            while p.startswith('//'):
                p = p[1:]
            try:
                from urllib import unquote
            except ImportError:
                from urllib.parse import unquote
            p = unquote(p)
        return os.path.dirname(p)
    m = macro(widget, 'PT_DIR')
    return m or os.getcwd()


def nomi_da_vtable(vt):
    """Prima colonna (Elemento) delle righe selezionate in una tabella."""
    if vt is None:
        return []
    try:
        if vt.getRowCount() == 0 or vt.getColumnCount() == 0:
            return []
        col = vt.getColumnData(0)
        return ['%s' % col.get(i) for i in range(col.size())]
    except Exception:
        return []


def contesto(widget, pv=None):
    model = widget.getDisplayModel()
    ctx = model.getUserData(CHIAVE)
    if ctx is None:
        with _lock_creazione:
            ctx = model.getUserData(CHIAVE)
            if ctx is None:
                ctx = Contesto(widget, did_da_pv(pv) if pv is not None else None)
                model.setUserData(CHIAVE, ctx)
                ctx.avvio()
    return ctx


# ----------------------------------------------------------------------------
class Contesto(object):
    def __init__(self, widget, did=None):
        self.ancora = widget
        self.did = did or macro(widget, 'DID') or ('%x' % id(self))
        self.dir = cartella_display(widget)
        cfg = macro(widget, 'PT_CONFIG') or 'pretune_config.yaml'
        if not os.path.isabs(cfg):
            cfg = os.path.join(self.dir, cfg)
        self.cfg_path = cfg
        self.cfg = None
        self.elenco = {}                   # nome -> descrizione (per la ricerca)
        self.info = {}                     # nome -> dispositivo dalla configurazione epik8s
        self.magapply = None
        self.pt = core.Pretune()
        self.risultati = []
        self.sel_ris = []
        self.sel_pt = []
        self.inp = {'cerca': '', 'n_step': None, 'valore': 0.0, 'ritardo': 2.0,
                    'descrizione': '', 'file': ''}
        self.pv = {}                       # nome PV -> RuntimePV (aperte per tutta la sessione)
        self.lock = threading.RLock()
        self.occupato = threading.Lock()
        self.stop = False
        self.log = []
        self.errore_avvio = None

    # ------------------------------------------------------------- avvio
    def avvio(self):
        try:
            self.cfg = core.Config.carica(self.cfg_path)
            self._carica_dispositivi()
            el, manc = core.carica_elenco([self.cfg.percorso(p) for p in self.cfg.elenco_magneti])
            for n, d in el.items():
                self.elenco.setdefault(n, d)
            self.pt = core.Pretune(n_step=self.cfg.n_step_default)
            self.scrivi_input('n_step', self.cfg.n_step_default)
            self.scrivi_input('ritardo', self.cfg.ritardo_default_s)
            self.msg('Configuration: %s' % self.cfg_path)
            if manc:
                self.msg('WARNING: element lists not found: %s' % ', '.join('%s' % m for m in manc))
            self.msg('%d power supplies (facility %s) from %s'
                     % (len(self.elenco), self.cfg.facility, self.cfg.conffile))
            if self.cfg.simulazione:
                self._avvio_simulazione()
            self.risultati = core.cerca(self.elenco, '', self.cfg.max_risultati)
        except Exception as e:
            self.errore_avvio = '%s' % e
            self.msg('STARTUP ERROR: %s' % e)
        self.aggiorna_vista()

    def _modulo_epik8s(self, nome):
        """Importa epik8sutil / magapply da opi/epik8s-opi/Scripts (come unibpm-opi, unimot-opi)."""
        d = os.path.normpath(os.path.join(self.dir, self.cfg.scripts_epik8s))
        if d not in sys.path:
            sys.path.insert(0, d)
        return __import__(nome)

    def _trova_conffile(self):
        """CONFFILE relativo alla cartella del display; se non c'e', lo si cerca
        risalendo di qualche livello (come epik8sutil.conf_to_dev)."""
        c = os.path.expandvars(self.cfg.conffile)
        if os.path.isabs(c):
            return c
        p = os.path.normpath(os.path.join(self.dir, c))
        d = self.dir
        for _ in range(5):
            if os.path.exists(p):
                return p
            d = os.path.dirname(d)
            if not d:
                break
            p = os.path.normpath(os.path.join(d, c))
        raise core.PretuneError('deployment configuration not found: %s (folder %s)' % (c, self.dir))

    def _carica_dispositivi(self):
        epik8sutil = self._modulo_epik8s('epik8sutil')
        conf = self._trova_conffile()
        dati = epik8sutil.load_conf(conf)
        iocs = epik8sutil.conf_to_iocs(conf, self.ancora, data=dati)
        glob = dati.get('facilities') or dati.get('facility') or 'ALL'
        devs = core.dispositivi_da_conf(iocs, self.cfg.gruppo, self.cfg.facility, glob)
        self.elenco = core.OrderedDict()
        self.info = {}
        doppi = []
        for d in devs:
            if d['nome'] in self.info:
                doppi.append(d['nome'])
                continue
            self.info[d['nome']] = d
            self.elenco[d['nome']] = core.descrizione_dispositivo(d)
            if self.cfg.limiti_da_configurazione:
                self.cfg.regole_extra[d['nome']] = core.regole_da_dispositivo(d)
        if doppi:
            self.msg('WARNING: names repeated in the configuration (first one used): %s'
                     % ', '.join(doppi[:6]))
        if not self.cfg.simulazione:
            self.magapply = self._modulo_epik8s('magapply')

    def px(self, nome):
        e = self.pt.trova(nome)
        if e is not None and e.prefix:
            return e.prefix
        d = self.info.get(nome)
        return d['prefix'] if d else ''

    def _avvio_simulazione(self):
        valori = {}
        f = self.cfg.percorso(self.cfg.dataset_simulazione)
        if f:
            try:
                p, _ = core.carica_file(f, self.cfg)
                core.risolvi_nomi(p, self.elenco, self.info)
                valori = dict((e.nome, e.finale) for e in p.elementi)
            except core.PretuneError as e:
                self.msg('Simulation: %s' % e)
        for nome in self.elenco:
            for base in (self.cfg.pv_sp(nome, self.px(nome)), self.cfg.pv_rb(nome, self.px(nome))):
                if base in self.pv or not base.startswith('loc://'):
                    continue
                # Il primo riferimento con il valore iniziale crea la PV locale;
                # l'oggetto resta aperto (altrimenti la PV locale sparirebbe).
                pv = PVUtil.createPV('%s(%s)' % (base, core._num(valori.get(nome, 0.0))),
                                     self.cfg.timeout_pv_ms)
                self.pv[base] = pv
        self.msg('SIMULATION MODE: no machine PV is written')

    def pronto(self):
        if self.errore_avvio:
            raise core.PretuneError('Window not initialized: %s' % self.errore_avvio)

    # -------------------------------------------------------- PV di macchina
    def _apri(self, nome):
        pv = self.pv.get(nome)
        if pv is None:
            pv = PVUtil.createPV(nome, self.cfg.timeout_pv_ms)
            self.pv[nome] = pv
        return pv

    def leggi(self, nomi_pv):
        out = {}
        for n in nomi_pv:
            try:
                v = PVUtil.getDouble(self._apri(n))
                out[n] = None if (v is None or math.isnan(v) or math.isinf(v)) else float(v)
            except Exception:
                out[n] = None
        return out

    def scrivi(self, valori_pv):
        errori = []
        for n, v in valori_pv.items():
            try:
                self._apri(n).write(float(v))
            except Exception as e:
                errori.append('%s (%s)' % (n, e))
        if errori:
            raise core.PretuneError('write failed for: %s' % '; '.join(errori))

    def leggi_sp(self, nomi=None):
        nomi = nomi if nomi is not None else self.pt.nomi()
        pv = dict((n, self.cfg.pv_sp(n, self.px(n))) for n in nomi)
        l = self.leggi(pv.values())
        return dict((n, l[pv[n]]) for n in nomi)

    def leggi_rb(self, nomi=None):
        nomi = nomi if nomi is not None else self.pt.nomi()
        pv = dict((n, self.cfg.pv_rb(n, self.px(n))) for n in nomi)
        l = self.leggi(pv.values())
        return dict((n, l[pv[n]]) for n in nomi)

    def stati_non_on(self, nomi=None):
        """Elementi il cui STATE_RB non e' ON (in simulazione nessuno)."""
        if self.cfg.simulazione or not self.cfg.richiedi_stato_on:
            return []
        out = []
        for n in (nomi if nomi is not None else self.pt.nomi()):
            try:
                s = '%s' % PVUtil.getString(self._apri(self.cfg.pv_st(n, self.px(n))))
            except Exception as e:
                s = 'n/a (%s)' % e
            if s.strip().upper() != 'ON':
                out.append('%s=%s' % (n, s))
        return out

    def aggiorna_letture(self, nomi=None):
        sp = self.leggi_sp(nomi)
        rb = self.leggi_rb(nomi)
        for n, v in sp.items():
            e = self.pt.trova(n)
            if e is not None:
                e.sp, e.rb = v, rb.get(n)
        return [n for n, v in sp.items() if v is None]

    # ------------------------------------------------------ widget e messaggi
    def w(self, nome):
        try:
            return ScriptUtil.findWidgetByName(self.ancora, nome)
        except Exception:
            return None

    def prop(self, nome, proprieta, valore):
        x = self.w(nome)
        if x is not None:
            try:
                x.setPropertyValue(proprieta, valore)
            except Exception:
                pass

    def scrivi_input(self, chiave, valore):
        pv = {'cerca': 'pt_cerca', 'n_step': 'pt_nstep', 'valore': 'pt_valore', 'ritardo': 'pt_ritardo',
              'descrizione': 'pt_descr', 'file': 'pt_file'}[chiave]
        self.inp[chiave] = valore
        try:
            PVUtil.writePV('loc://%s_%s' % (pv, self.did), valore, 1000)
        except Exception:
            pass

    def msg(self, testo):
        riga = '%s  %s' % (time.strftime('%H:%M:%S'), testo)
        self.log.append(riga)
        self.log = self.log[-200:]
        self.prop('lbl_log', 'text', '\n'.join(reversed(self.log[-7:])))

    def registro(self, testo):
        if self.cfg is not None:
            modo = 'SIM' if self.cfg.simulazione else 'MACHINE'
            core.registra(self.cfg.percorso(self.cfg.registro), '[%s] %s' % (modo, testo))

    def conferma(self, testo):
        return bool(ScriptUtil.showConfirmationDialog(self.ancora, testo))

    def errore(self, testo):
        self.msg('ERROR: %s' % testo.split('\n')[0])
        ScriptUtil.showErrorDialog(self.ancora, testo)

    # ----------------------------------------------------------------- vista
    def aggiorna_vista(self):
        with self.lock:
            cfg = self.cfg
            pt = self.pt
            # risultati della ricerca
            tab = []
            for n in self.risultati:
                d = self.info.get(n)
                if d:
                    tab.append([n, d['zona'], d['func'], d['prefix']])
                else:
                    tab.append([n, '', '', self.elenco.get(n, '')])
            x = self.w('tbl_risultati')
            if x is not None:
                x.setValue(tab)
            self.prop('lbl_nris', 'text', '%d / %d' % (len(self.risultati), len(self.elenco)))
            # modalita'
            if cfg is None:
                self.prop('lbl_modo', 'text', 'INVALID CONFIGURATION')
                self.prop('lbl_modo', 'background_color', C_ERR)
                return
            if cfg.simulazione:
                self.prop('lbl_modo', 'text', 'SIMULATION')
                self.prop('lbl_modo', 'background_color', C_SIM)
            else:
                self.prop('lbl_modo', 'text', 'MACHINE')
                self.prop('lbl_modo', 'background_color', C_MAC)
            # tabella del pretune
            x = self.w('tbl_pretune')
            if x is not None:
                x.setValue(pt.righe(cfg))
            t = pt.tipo
            testo, col = {core.ASSOLUTO: ('ABSOLUTE', C_ASS), core.RELATIVO: ('RELATIVE', C_REL),
                          core.MISTO: ('MIXED (error)', C_ERR)}.get(t, ('undefined', C_NO))
            self.prop('lbl_tipo', 'text', testo)
            self.prop('lbl_tipo', 'background_color', col)
            self.prop('lbl_nel', 'text', '%d elements' % len(pt.elementi))
            if pt.armato:
                self.prop('lbl_step', 'text', 'ARMED   step %d / %d%s'
                          % (pt.k, pt.n_step, '   (BEYOND)' if pt.oltre() else ''))
                self.prop('lbl_step', 'background_color', C_OLTRE if pt.oltre() else C_ARM)
            else:
                self.prop('lbl_step', 'text', 'not armed   (%d steps)' % pt.n_step)
                self.prop('lbl_step', 'background_color', C_NO)
            try:
                PVUtil.writePV('loc://pt_prog_%s' % self.did,
                               min(100.0, max(0.0, 100.0 * pt.k / pt.n_step)) if pt.armato else 0.0, 1000)
            except Exception:
                pass
            f = pt.file or pt.origine or '(new, not saved)'
            self.prop('lbl_file', 'text', '%s%s' % ('* ' if pt.modificato else '', f))
            for c in CMD_DEFINIZIONE:
                self.prop(c, 'enabled', not pt.armato)
            for c in CMD_ESECUZIONE:
                self.prop(c, 'enabled', pt.armato)

    # ----------------------------------------------------------- ingressi
    def ingressi(self, valori):
        """Chiamata da pt_inputs.py con i valori correnti delle PV locali di ingresso."""
        with self.lock:
            cerca_prima = self.inp.get('cerca')
            self.inp.update(valori)
            if self.cfg is None:
                return
            if valori.get('cerca') != cerca_prima or not self.risultati:
                try:
                    self.risultati = core.cerca(self.elenco, valori.get('cerca'), self.cfg.max_risultati)
                except core.PretuneError as e:
                    self.risultati = []
                    self.msg('%s' % e)
            n = valori.get('n_step')
            if n is not None and not (isinstance(n, float) and math.isnan(n)):
                try:
                    self.pt.imposta_n_step(n)
                except core.PretuneError as e:
                    self.msg('%s' % e)
                    self.scrivi_input('n_step', self.pt.n_step)
            d = valori.get('descrizione')
            if d is not None and not self.pt.armato:
                self.pt.descrizione = d
        self.aggiorna_vista()

    def selezione(self, sel_ris, sel_pt):
        with self.lock:
            self.sel_ris = sel_ris
            self.sel_pt = sel_pt

    # ----------------------------------------------------------- comandi
    def comando(self, nome):
        if nome == 'cmd_stop':
            self.stop = True
            self.msg('STOP requested')
            self.registro('STOP requested by the operator')
            return
        if not self.occupato.acquire(False):
            self.msg('Operation in progress: wait for it to finish or press STOP')
            return
        try:
            self.stop = False
            self.pronto()
            f = getattr(self, '_' + nome[4:], None)
            if f is None:
                raise core.PretuneError('unknown command: %s' % nome)
            f()
        except core.PretuneError as e:
            self.errore('%s' % e)
        except Exception:
            self.errore('Unexpected error:\n%s' % traceback.format_exc())
        finally:
            self.occupato.release()
            self.aggiorna_vista()

    def _righe_o_tutte(self, azione):
        nomi = [n for n in self.sel_pt if self.pt.trova(n) is not None]
        if nomi:
            return nomi
        if not self.pt.elementi:
            raise core.PretuneError('the dataset has no elements')
        if not self.conferma('No row selected: %s for ALL %d elements?'
                             % (azione, len(self.pt.elementi))):
            return []
        return self.pt.nomi()

    # definizione ---------------------------------------------------------
    def _aggiungi_sel(self):
        nomi = [n for n in self.sel_ris if n in self.elenco]
        if not nomi:
            if len(self.risultati) == 1:
                nomi = list(self.risultati)
            else:
                raise core.PretuneError('select one or more elements in the search results')
        self._aggiungi(nomi)

    def _aggiungi_tutti(self):
        nomi = list(self.risultati)
        if not nomi:
            raise core.PretuneError('no results to add')
        if len(nomi) > 20 and not self.conferma('Add %d elements to the pretune?' % len(nomi)):
            return
        self._aggiungi(nomi)

    def _aggiungi(self, nomi):
        n = self.pt.aggiungi(nomi, self.elenco,
                             dict((k, self.info[k]['prefix']) for k in nomi if k in self.info))
        nuovi = nomi if n else []
        illeggibili = self.aggiorna_letture(nuovi) if nuovi else []
        self.msg('Added %d elements (%d already present)' % (n, len(nomi) - n))
        if illeggibili:
            self.msg('WARNING: setpoint not readable for %s' % ', '.join(illeggibili[:6]))

    def _valore(self):
        v = self.inp.get('valore')
        if v is None or (isinstance(v, float) and math.isnan(v)):
            raise core.PretuneError('enter a number in the "Value" field')
        return v

    def _imposta_finale(self):
        v = self._valore()
        nomi = self._righe_o_tutte('set the final value %s' % self.cfg.fmt(v))
        if nomi:
            self.pt.imposta_finale(nomi, v)
            self.msg('Final value %s for %d elements (ABSOLUTE dataset)' % (self.cfg.fmt(v), len(nomi)))

    def _imposta_delta(self):
        v = self._valore()
        nomi = self._righe_o_tutte('set the delta %+g' % v)
        if nomi:
            self.pt.imposta_delta(nomi, v)
            self.msg('Delta %+g for %d elements (RELATIVE dataset)' % (v, len(nomi)))

    def _finale_attuale(self):
        nomi = self._righe_o_tutte('copy the current setpoint as final value')
        if nomi:
            self.aggiorna_letture(nomi)
            self.pt.finale_da_attuale(nomi)
            self.msg('Final value = current setpoint for %d elements' % len(nomi))

    def _azzera(self):
        nomi = self._righe_o_tutte('clear final values/deltas')
        if nomi:
            self.pt.azzera(nomi)
            self.msg('Values cleared for %d elements' % len(nomi))

    def _rimuovi(self):
        nomi = [n for n in self.sel_pt if self.pt.trova(n) is not None]
        if not nomi:
            raise core.PretuneError('select the rows to remove in the pretune table')
        self.msg('Removed %d elements' % self.pt.rimuovi(nomi))

    # file ------------------------------------------------------------------
    def _scarta_modifiche(self):
        return (not self.pt.modificato or not self.pt.elementi or
                self.conferma('The current pretune has unsaved changes. Continue and discard them?'))

    def _nuovo(self):
        if not self._scarta_modifiche():
            return
        self.pt = core.Pretune(n_step=self.cfg.n_step_default)
        self.scrivi_input('descrizione', '')
        self.scrivi_input('n_step', self.cfg.n_step_default)
        self.scrivi_input('file', '')
        self.msg('New pretune')

    def _carica(self):
        f = (self.inp.get('file') or '').strip()
        if not f:
            raise core.PretuneError('enter the file to load ("File" field or "..." button)')
        if not os.path.isabs(f):
            f = os.path.join(self.cfg.percorso(self.cfg.cartella_pretune), f)
        if not self._scarta_modifiche():
            return
        p, avvisi = core.carica_file(f, self.cfg, self.elenco)
        rinominati, ignoti = core.risolvi_nomi(p, self.elenco, self.info)
        if ignoti:
            raise core.PretuneError(
                'Elements of the file not in the configuration (facility %s): %s\n'
                'The file was not loaded.' % (self.cfg.facility, ', '.join(ignoti[:12])))
        if rinominati:
            avvisi.append('names aligned to the configuration: %s' % ', '.join(rinominati[:6]))
        if p.file is None:
            cambiati = core.modulo_per_unipolari(p, self.info)
            if cambiati:
                avvisi.append('unipolar power supplies, current magnitude used: %s'
                              % ', '.join(cambiati[:6]))
        self.pt = p
        self.scrivi_input('descrizione', p.descrizione)
        self.scrivi_input('n_step', p.n_step)
        illeggibili = self.aggiorna_letture()
        self.msg('Loaded %s: %s, %d elements, %d steps'
                 % (os.path.basename(f), (p.tipo or '').upper(), len(p.elementi), p.n_step))
        for a in avvisi:
            self.msg(a)
        if illeggibili:
            self.msg('WARNING: setpoint not readable for %s' % ', '.join(illeggibili[:6]))

    def _autore(self):
        try:
            from java.lang import System
            return '%s' % System.getProperty('user.name')
        except Exception:
            return os.environ.get('USER', '')

    def _salva(self):
        if not self.pt.file:
            return self._salva_come()
        if not self.conferma('Overwrite %s ?' % self.pt.file):
            return
        self._scrivi_file(self.pt.file)

    def _salva_come(self):
        self.pt.to_text()                       # verifica prima di aprire il dialogo
        cartella = self.cfg.percorso(self.cfg.cartella_pretune)
        iniziale = self.pt.file or os.path.join(cartella, 'pretune_%s.yaml' % time.strftime('%Y%m%d_%H%M'))
        f = ScriptUtil.showSaveAsDialog(self.ancora, iniziale)
        if not f:
            return
        f = '%s' % f
        if os.path.splitext(f)[1].lower() not in ('.yaml', '.yml'):
            f += '.yaml'
        self._scrivi_file(f)

    def _scrivi_file(self, f):
        self.pt.salva(f, self._autore())
        self.scrivi_input('file', f)
        self.msg('Saved %s' % f)
        self.registro('saved pretune %s (%s, %d elements, %d steps)'
                      % (f, self.pt.tipo, len(self.pt.elementi), self.pt.n_step))

    # esecuzione ------------------------------------------------------------
    def _leggi(self):
        if not self.pt.elementi:
            raise core.PretuneError('the dataset has no elements')
        ill = self.aggiorna_letture()
        self.msg('Values read' + (' (not readable: %s)' % ', '.join(ill[:6]) if ill else ''))

    def _arma(self):
        spenti = self.stati_non_on()
        if spenti:
            raise core.PretuneError('Power supplies not ON (the pretune moves currents only):\n'
                                    + '\n'.join('  ' + s for s in spenti[:15]))
        sp = self.leggi_sp()
        avvisi = self.pt.arma(sp, self.cfg)
        self.aggiorna_letture()
        testo = ['ARM the pretune?', '', self.pt.riepilogo(self.cfg),
                 'Mode: %s' % ('SIMULATION' if self.cfg.simulazione else 'MACHINE')]
        if avvisi:
            testo += [''] + ['Warning: %s' % a for a in avvisi]
        testo += ['', 'The current setpoints are captured as the starting point (step 0).']
        if not self.conferma('\n'.join(testo)):
            self.pt.disarma()
            self.msg('Arming cancelled')
            return
        self.msg('Pretune ARMED: %s, %d elements, %d steps' % (self.pt.tipo, len(self.pt.elementi),
                                                              self.pt.n_step))
        self.registro('ARMED %s %s: %d elements, %d steps, start = {%s}'
                      % (self.pt.tipo, self.pt.origine or '(not saved)', len(self.pt.elementi),
                         self.pt.n_step, ', '.join('%s: %s' % (e.nome, core._num(e.start))
                                                   for e in self.pt.elementi)))

    def _disarma(self):
        pt = self.pt
        if pt.k not in (0, pt.n_step) and not self.conferma(
                'The pretune is at step %d / %d (neither the start nor the final set). '
                'Disarm anyway?\n'
                'The magnets stay at their current values.' % (pt.k, pt.n_step)):
            return
        self.registro('DISARMED at step %d / %d' % (pt.k, pt.n_step))
        pt.disarma()
        self.aggiorna_letture()
        self.msg('Pretune disarmed')

    def _step_avanti(self):
        self._vai(self.pt.k + 1, interattivo=True)

    def _step_indietro(self):
        self._vai(self.pt.k - 1, interattivo=True)

    def _esegui_fine(self):
        self._sequenza(self.pt.n_step)

    def _torna_inizio(self):
        if self.pt.k > 0 and not self.conferma('Bring the magnets back to the starting set (step 0) in %d steps?'
                                               % self.pt.k):
            return
        self._sequenza(0)

    def _sequenza(self, k_finale):
        pt = self.pt
        if not pt.armato:
            raise core.PretuneError('arm the pretune first')
        verso = 1 if k_finale > pt.k else -1
        primo = True
        while pt.k != k_finale:
            if self.stop:
                self.msg('Sequence stopped at step %d / %d' % (pt.k, pt.n_step))
                return
            if not primo:
                self._attesa(self.inp.get('ritardo') or 0.0)
                if self.stop:
                    self.msg('Sequence stopped at step %d / %d' % (pt.k, pt.n_step))
                    return
            self._vai(pt.k + verso, interattivo=primo, automatico=True)
            primo = False
        self.msg('Reached step %d / %d' % (pt.k, pt.n_step))

    def _attesa(self, secondi):
        try:
            secondi = float(secondi)
        except (TypeError, ValueError):
            secondi = 0.0
        fine = time.time() + max(0.0, secondi)
        while time.time() < fine and not self.stop:
            time.sleep(0.1)

    def _vai(self, k_nuovo, interattivo=True, automatico=False):
        pt = self.pt
        if not pt.armato:
            raise core.PretuneError('arm the pretune before applying steps')
        if not pt.k_ammesso(k_nuovo):
            self.msg('Already at step %d / %d (an absolute pretune does not go further)' % (pt.k, pt.n_step))
            return
        # 0) relativo oltre il set previsto: limiti verificati sullo step, conferma all'uscita da 0..N
        err = pt.verifica_step(k_nuovo, self.cfg)
        if err:
            raise core.PretuneError('Step %d would exceed the limits:\n- %s' % (k_nuovo, '\n- '.join(err)))
        if pt.oltre(k_nuovo) and not pt.oltre():
            testo = ('Step %d goes BEYOND the defined change (steps 0..%d): the same change per step '
                     'is applied again. Continue?' % (k_nuovo, pt.n_step))
            if not interattivo:
                raise core.PretuneError(testo.split(':')[0] + ': sequence stopped.')
            if not self.conferma(testo):
                self.msg('Step cancelled')
                return
        # 1) i setpoint attuali sono quelli attesi allo step corrente?
        sp = self.leggi_sp()
        inc = pt.incoerenze(sp, self.cfg.tolleranza_coerenza)
        if inc:
            det = '\n'.join('  %s: expected %s, read %s' % (n, self.cfg.fmt(a), self.cfg.fmt(l) or 'n/a')
                            for n, a, l in inc[:12])
            testo = ('The current setpoints do not match step %d:\n%s\n' % (pt.k, det))
            if not interattivo:
                self.registro('STOPPED: setpoint mismatch at step %d' % pt.k)
                raise core.PretuneError(testo + '\nSequence stopped.')
            if not self.conferma(testo + '\nApply step %d anyway?' % k_nuovo):
                self.msg('Step cancelled')
                return
        # 2) scrittura
        valori = pt.valori_step(k_nuovo)
        if self.magapply is not None and self.cfg.attendi_readback:
            esito = self._applica_magapply(valori)
        else:
            esito = None
            self.scrivi(dict((self.cfg.pv_sp(n, self.px(n)), v) for n, v in valori.items()))
        k_prec = pt.k
        pt.k = k_nuovo
        self.registro('step %d -> %d: {%s}' % (k_prec, k_nuovo,
                                               ', '.join('%s: %s' % (n, core._num(v)) for n, v in valori.items())))
        self.msg('Applied step %d / %d' % (k_nuovo, pt.n_step))
        self.aggiorna_letture()
        self.aggiorna_vista()
        # 3) attesa readback (in macchina gia' fatta da magapply)
        if esito is not None:
            if self.magapply.incomplete(esito):
                testo = self.magapply.summary(esito, len(valori))
                if automatico:
                    self.registro('STOPPED at step %d: %s' % (k_nuovo, testo.replace('\n', ' ')))
                    raise core.PretuneError(testo + '\nSequence stopped.')
                self.msg('WARNING: step %d incomplete, see message' % k_nuovo)
                ScriptUtil.showMessageDialog(self.ancora, testo)
            self.aggiorna_letture()
        elif self.cfg.attendi_readback:
            fuori = self._attendi_readback(valori)
            if fuori:
                testo = ('Readback not within %s A after %s s for: %s'
                         % (self.cfg.fmt(self.cfg.tolleranza_readback), self.cfg.timeout_readback_s,
                            ', '.join(fuori[:8])))
                if automatico:
                    self.registro('STOPPED: ' + testo)
                    raise core.PretuneError(testo + '\nSequence stopped.')
                self.msg('WARNING: ' + testo)
            self.aggiorna_letture()

    def _applica_magapply(self, valori):
        """Scrive CURRENT_SP e attende CURRENT_RB entro tolleranza (magapply.apply).
        Nessuno stato richiesto: gli alimentatori devono gia' essere ON (verificato all'armo)."""
        dispositivi = [{'base': '%s:%s' % (self.px(n), n), 'current': float(v), 'state': ''}
                       for n, v in valori.items()]
        return self.magapply.apply(dispositivi, tolerance=float(self.cfg.tolleranza_readback),
                                   force_current=True, timeout=float(self.cfg.timeout_readback_s))

    def _attendi_readback(self, valori):
        fine = time.time() + float(self.cfg.timeout_readback_s)
        tol = float(self.cfg.tolleranza_readback)
        while True:
            rb = self.leggi_rb(list(valori.keys()))
            fuori = [n for n, v in valori.items() if rb.get(n) is None or abs(rb[n] - v) > tol]
            if not fuori or self.stop or time.time() > fine:
                return fuori
            time.sleep(0.2)

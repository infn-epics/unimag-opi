#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Genera pretune.bob (display Phoebus della finestra Pretune).

    python3 strumenti/genera_bob.py  ->  ../pretune.bob

Il layout e' descritto qui in coordinate assolute; modificare questo file e
rigenerare invece di ritoccare l'XML a mano.
"""
import os
from xml.sax.saxutils import escape, quoteattr

QUI = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(os.path.dirname(QUI), 'pretune.bob')

W, H = 1400, 856   # entra nella scheda di AccumulatorMain_v2.bob (1690 x 900)
FONT = 'Liberation Sans'

# PV locali (stessi nomi usati in pt_phoebus.py: loc://<nome>_<DID>)
def loc(nome, init=None, tipo=None):
    s = 'loc://%s_$(DID)' % nome
    if tipo:
        s += '<%s>' % tipo
    if init is not None:
        s += '(%s)' % init
    return s

PV_CERCA = loc('pt_cerca', '""')
PV_NSTEP = loc('pt_nstep', '10')
PV_VALORE = loc('pt_valore', '0')
PV_RITARDO = loc('pt_ritardo', '2')
PV_DESCR = loc('pt_descr', '""')
PV_FILE = loc('pt_file', '""')
PV_PROG = loc('pt_prog', '0')
PV_SELRIS = loc('pt_selris', tipo='VTable')
PV_SELPT = loc('pt_selpt', tipo='VTable')

widgets = []


def col(rgb, tag):
    r, g, b = rgb
    return '<%s><color red="%d" green="%d" blue="%d"></color></%s>' % (tag, r, g, b, tag)


def font(size=14, style='REGULAR'):
    return '<font><font family="%s" style="%s" size="%.1f"></font></font>' % (FONT, style, size)


def geo(x, y, w, h):
    return '<x>%d</x><y>%d</y><width>%d</width><height>%d</height>' % (x, y, w, h)


def add(tipo, versione, nome, x, y, w, h, *extra):
    widgets.append('<widget type="%s" version="%s"><name>%s</name>%s%s</widget>'
                   % (tipo, versione, escape(nome), geo(x, y, w, h), ''.join(extra)))


def tag(t, v):
    return '<%s>%s</%s>' % (t, escape(str(v)), t)


def pannello(nome, x, y, w, h, sfondo=(242, 244, 247)):
    add('rectangle', '2.0.0', nome, x, y, w, h, tag('line_width', 1), col((180, 185, 195), 'line_color'),
        col(sfondo, 'background_color'), tag('corner_width', 8), tag('corner_height', 8))


def etichetta(nome, testo, x, y, w, h, size=13, style='REGULAR', colore=(30, 30, 30), sfondo=None,
              centro=False, alto=False, tooltip=None, visibile=True, scripts=''):
    ex = [tag('text', testo), font(size, style), col(colore, 'foreground_color')]
    if sfondo:
        ex += [col(sfondo, 'background_color'), tag('transparent', 'false')]
    ex += [tag('horizontal_alignment', 1 if centro else 0), tag('vertical_alignment', 0 if alto else 1),
           tag('wrap_words', 'true')]
    if tooltip:
        ex.append(tag('tooltip', tooltip))
    if not visibile:
        ex.append(tag('visible', 'false'))
    ex.append(scripts)
    add('label', '2.0.0', nome, x, y, w, h, *ex)


def entrata(nome, pv, x, y, w, h, tooltip, numero=False, decimali=None):
    ex = [tag('pv_name', pv), font(14), tag('show_units', 'false'), tag('tooltip', tooltip)]
    if decimali is not None:
        ex += [tag('format', 1), tag('precision', decimali)]
    add('textentry', '3.0.0', nome, x, y, w, h, *ex)


def pulsante(nome, testo, x, y, w, h, tooltip, sfondo=(225, 228, 233), colore=(20, 20, 20), bold=False):
    azione = ('<actions><action type="execute"><script file="pt_cmd.py"></script>'
              '<description>%s</description></action></actions>' % escape(testo))
    add('action_button', '3.0.0', nome, x, y, w, h, azione, tag('text', testo),
        font(13, 'BOLD' if bold else 'REGULAR'), col(sfondo, 'background_color'), col(colore, 'foreground_color'),
        tag('tooltip', tooltip))


def tabella(nome, x, y, w, h, colonne, pv_sel):
    cols = ''.join('<column><name>%s</name><width>%d</width><editable>false</editable></column>'
                   % (escape(n), cw) for n, cw in colonne)
    add('table', '2.0.0', nome, x, y, w, h, font(13), tag('show_toolbar', 'false'),
        '<columns>%s</columns>' % cols, tag('editable', 'false'), tag('row_selection_mode', 'true'),
        tag('selection_pv', pv_sel))


def script(file, pvs, check=False):
    righe = ''.join('<pv_name trigger="true">%s</pv_name>' % escape(p) for p in pvs)
    return ('<scripts><script file=%s check_connections="%s">%s</script></scripts>'
            % (quoteattr(file), 'true' if check else 'false', righe))


BLU = (25, 55, 100)

# ---------------------------------------------------------------- intestazione
pannello('sfondo_testata', 0, 0, W, 50, BLU)
etichetta('titolo', 'REDD  \u00b7  Magnet pretune', 16, 8, 700, 34, 20, 'BOLD', (255, 255, 255))
etichetta('lbl_modo', '...', 1170, 10, 215, 30, 15, 'BOLD', (0, 0, 0), (200, 200, 200), centro=True,
          tooltip='SIMULATION: local loc:// PVs (nothing is written to the machine). '
                  'MACHINE: PVs <P>:<R>:CURRENT_SP, steps applied with magapply. '
                  'Set with "simulation" in pretune_config.yaml.')

# ---------------------------------------------------------------------- file
etichetta('lbl_tfile', 'File', 12, 60, 40, 28, 13, 'BOLD')
entrata('pt_file', PV_FILE, 55, 60, 690, 28,
        'Pretune file to load (.yaml), restore CSV (.csv) or machine dataset (.dat, ...). '
        'Relative paths: pretune_dir of the configuration.')
add('fileselector', '2.0.0', 'sel_file', 750, 60, 32, 28, tag('pv_name', PV_FILE),
    tag('filespace', 1), tag('component', 0), tag('tooltip', 'Choose a file...'))
pulsante('cmd_carica', 'Load', 790, 59, 95, 30, 'Load the file given in the File field')
pulsante('cmd_salva', 'Save', 890, 59, 95, 30, 'Save to the current file (asks for a name if the dataset has no file yet)')
pulsante('cmd_salva_come', 'Save as...', 990, 59, 125, 30, 'Save the dataset to a new .yaml file')
pulsante('cmd_nuovo', 'New', 1120, 59, 95, 30, 'New empty pretune dataset')
etichetta('lbl_file', '', 14, 92, 1370, 20, 11, 'ITALIC', (70, 70, 70),
          tooltip='Current file (* = unsaved changes)')

# ------------------------------------------------------------------- ricerca
Y0 = 118
pannello('pannello_ricerca', 10, Y0, 420, 560)
etichetta('lbl_tricerca', 'Search elements', 22, Y0 + 6, 250, 24, 15, 'BOLD', BLU)
entrata('pt_cerca', PV_CERCA, 22, Y0 + 34, 300, 28,
        'Text searched in name, zone, function or PV prefix (press Enter). '
        'Several space-separated terms = union; * ? [..] = wildcards on the name; re:<expression> = regex.')
etichetta('lbl_nris', '', 326, Y0 + 34, 96, 28, 12, centro=True, tooltip='results / elements available')
etichetta('lbl_hricerca', 'E.g.: QUATR  |  QUA?-00[1-3]  |  ACCUMULATOR  |  CHH* CVV*  |  re:^SPT', 22, Y0 + 64, 400, 22,
          11, 'ITALIC', (90, 90, 90))
tabella('tbl_risultati', 22, Y0 + 90, 398, 414,
        [('Element', 92), ('Zone', 88), ('Func.', 46), ('PV prefix', 164)], PV_SELRIS)
pulsante('cmd_aggiungi_sel', 'Add selected  >>', 22, Y0 + 512, 196, 34,
         'Add the selected elements to the pretune (Ctrl/Shift for multiple selection)', bold=True)
pulsante('cmd_aggiungi_tutti', 'Add all results', 224, Y0 + 512, 196, 34,
         'Add all search results to the pretune')

# ------------------------------------------------------------------- dataset
X1 = 440
pannello('pannello_dataset', X1, Y0, 950, 560)
etichetta('lbl_tdataset', 'Pretune dataset', X1 + 12, Y0 + 6, 200, 24, 15, 'BOLD', BLU)
etichetta('lbl_nel', '', X1 + 215, Y0 + 6, 130, 24, 12)
etichetta('lbl_ttipo', 'Type', X1 + 360, Y0 + 6, 40, 24, 13, 'BOLD')
etichetta('lbl_tipo', 'undefined', X1 + 400, Y0 + 4, 170, 28, 14, 'BOLD', (255, 255, 255), (200, 200, 200),
          centro=True, tooltip='ABSOLUTE: final values defined. RELATIVE: deltas defined. '
                               'The type follows from how the values are defined.')
etichetta('lbl_tnstep', 'Steps', X1 + 600, Y0 + 6, 70, 24, 13, 'BOLD')
entrata('pt_nstep', PV_NSTEP, X1 + 670, Y0 + 4, 80, 28,
        'Number of steps dividing the interval (final set - current set) or the delta', decimali=0)
etichetta('lbl_tdescr', 'Description', X1 + 12, Y0 + 40, 95, 26, 13, 'BOLD')
entrata('pt_descr', PV_DESCR, X1 + 110, Y0 + 39, 828, 28, 'Description saved in the pretune file')
COLONNE_PT = [('Element', 110), ('Start / current', 108), ('Final', 100), ('Δ total', 95),
              ('Δ / step', 90), ('Set at step k', 100), ('SP read', 100), ('RB read', 100), ('Notes', 120)]
tabella('tbl_pretune', X1 + 12, Y0 + 74, 926, 370, COLONNE_PT, PV_SELPT)
YE = Y0 + 452
etichetta('lbl_tvalore', 'Value [A]', X1 + 12, YE + 2, 82, 28, 13, 'BOLD')
entrata('pt_valore', PV_VALORE, X1 + 95, YE + 1, 100, 30,
        'Value used by "Set FINAL" (target value) or "Set DELTA" (algebraic change)')
pulsante('cmd_imposta_finale', 'Set FINAL', X1 + 205, YE, 150, 32,
         'Target value for the selected rows -> ABSOLUTE pretune', (205, 220, 245), bold=True)
pulsante('cmd_imposta_delta', 'Set DELTA', X1 + 360, YE, 170, 32,
         'Change with respect to the current set for the selected rows -> RELATIVE pretune', (230, 215, 245),
         bold=True)
pulsante('cmd_finale_attuale', 'Final = current', X1 + 535, YE, 135, 32,
         'Copy the current setpoint as final value (starting point to edit an absolute pretune)')
pulsante('cmd_azzera', 'Clear values', X1 + 675, YE, 120, 32, 'Clear final value / delta of the selected rows')
pulsante('cmd_rimuovi', 'Remove rows', X1 + 800, YE, 138, 32, 'Remove the selected rows from the dataset')
etichetta('lbl_hdataset',
          'Final value -> ABSOLUTE pretune;  delta -> RELATIVE pretune (they cannot be mixed). '
          'Commands act on the selected rows; with no selection, on all rows (after confirmation). '
          '"Start / current" = SP read (preview) or the set captured when arming.',
          X1 + 12, YE + 38, 926, 66, 11, 'ITALIC', (90, 90, 90), alto=True)

# ---------------------------------------------------------------- esecuzione
Y2 = 686
pannello('pannello_esecuzione', 10, Y2, 1380, 166)
etichetta('lbl_tesec', 'Execution', 22, Y2 + 6, 150, 24, 15, 'BOLD', BLU)
R1, R2, R3 = Y2 + 34, Y2 + 78, Y2 + 124
pulsante('cmd_leggi', 'Read values', 22, R1, 140, 36, 'Read setpoint and readback of the dataset elements')
pulsante('cmd_arma', 'ARM (capture current set)', 167, R1, 215, 36,
         'Check that the power supplies are ON, capture the current setpoints as step 0, '
         'check the limits (deployment configuration + pretune_config.yaml) and enable the steps',
         (250, 225, 120), bold=True)
pulsante('cmd_disarma', 'Disarm', 387, R1, 100, 36, 'End the pretune (the magnets stay where they are)')
etichetta('lbl_tritardo', 'Delay [s]', 505, R1 + 4, 85, 28, 13, 'BOLD')
entrata('pt_ritardo', PV_RITARDO, 590, R1 + 3, 70, 30, 'Pause between steps in automatic execution',
        decimali=1)
pulsante('cmd_step_indietro', 'Step  -1', 22, R2, 110, 36, 'Go back to the previous step', bold=True)
pulsante('cmd_step_avanti', 'Step  +1', 137, R2, 110, 36, 'Apply the next step (a relative pretune can go beyond the last step)', (190, 230, 190), bold=True)
pulsante('cmd_esegui_fine', 'Run to the end', 252, R2, 170, 36,
         'Apply the remaining steps in sequence, with the given delay')
pulsante('cmd_torna_inizio', 'Back to start', 427, R2, 140, 36,
         'Bring the magnets gradually back to the starting set (step 0)')
pulsante('cmd_stop', 'STOP', 572, R2, 110, 36, 'Stop the automatic execution after the current step',
         (215, 50, 50), (255, 255, 255), bold=True)
etichetta('lbl_step', 'not armed', 22, R3, 300, 34, 15, 'BOLD', (0, 0, 0), (200, 200, 200), centro=True)
add('progressbar', '2.0.0', 'barra_step', 330, R3 + 4, 352, 26, tag('pv_name', PV_PROG),
    tag('limits_from_pv', 'false'), tag('minimum', '0.0'), tag('maximum', '100.0'),
    col((60, 170, 80), 'fill_color'))
etichetta('lbl_log', '', 700, Y2 + 8, 680, 150, 11, colore=(20, 20, 20), sfondo=(255, 255, 255), alto=True,
          tooltip='Messages (newest first). Operations are recorded in the log file.')

# --------------------------------------------- portatori degli script (invisibili)
etichetta('script_ingressi', '', 0, 0, 1, 1, visibile=False,
          scripts=script('pt_inputs.py', [PV_CERCA, PV_NSTEP, PV_VALORE, PV_RITARDO, PV_DESCR, PV_FILE]))
etichetta('script_selezione', '', 1, 0, 1, 1, visibile=False,
          scripts=script('pt_selection.py', [PV_SELRIS, PV_SELPT]))

xml = ['<?xml version="1.0" encoding="UTF-8"?>',
       '<!-- Generated by strumenti/genera_bob.py: edit the generator and regenerate -->',
       '<display version="2.0.0">',
       tag('name', 'REDD - Pretune'), tag('width', W), tag('height', H),
       col((250, 250, 252), 'background_color')]
xml += ['  ' + w for w in widgets]
xml.append('</display>')
with open(OUT, 'w', encoding='utf-8') as f:
    f.write('\n'.join(xml) + '\n')
print('scritto', OUT, '(%d widget)' % len(widgets))

# -*- coding: utf-8 -*-
"""Imitazione in Python 3 + PyYAML di epik8sutil.load_conf / conf_to_iocs (solo per i test):
values.yaml + fusione dei values-*.yaml fratelli, facility per file, iocDefaults."""
import os
import yaml


def _deep_merge(dst, src):
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            _deep_merge(dst[k], v)
        else:
            dst[k] = v
    return dst


def load_conf(confpath):
    data = yaml.safe_load(open(confpath))
    confdir = os.path.dirname(confpath) or '.'
    if os.path.basename(confpath) != 'values.yaml':
        return data
    root_fac = data.get('facility')
    root_facs = data.get('facilities')
    default = root_facs if root_facs is not None else root_fac

    def tag(src, fallback, name):
        iocs = ((src or {}).get('epicsConfiguration') or {}).get('iocs') or {}
        fac = src.get('facilities', src.get('facility', fallback))
        for ioc in iocs.values():
            if isinstance(ioc, dict):
                ioc['_source'] = name
                if fac is not None and ioc.get('facilities') is None and ioc.get('facility') is None:
                    ioc['facility'] = fac
    tag(data, default, 'values.yaml')
    for f in sorted(os.listdir(confdir)):
        if f.startswith('values-') and f.endswith('.yaml'):
            extra = yaml.safe_load(open(os.path.join(confdir, f)))
            if isinstance(extra, dict):
                tag(extra, default, f)
                _deep_merge(data, extra)
    if root_fac is not None:
        data['facility'] = root_fac
    return data


def conf_to_iocs(confpath, widget, data=None):
    data = data if data is not None else load_conf(confpath)
    iocs = list(data['epicsConfiguration']['iocs'].values())
    dflt = data.get('iocDefaults') or {}
    out = []
    for ioc in iocs:
        t = ioc.get('template') or ioc.get('devtype') or ''
        if t in dflt:
            m = dict(dflt[t])
            m.update(ioc)
            ioc = m
        out.append(ioc)
    return out

"""Adapt the same Galpi field logic to the browser's local HWPX source."""
from galpi.form_reply import recognize
from . import document


def suggest(raw, key, stamp, args, *, selected=None):
    base = document.apply("template-suggest",key,args,raw,stamp,selected=selected)
    return recognize(raw,key,stamp,base,expand=not selected and not args.get("through"))

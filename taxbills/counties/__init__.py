"""County parsers. Each module exposes a SPEC; the registry picks them up from here."""

from . import frederick, montgomery, wake

# Order shown in the picker.
SPECS = [frederick.SPEC, montgomery.SPEC, wake.SPEC]

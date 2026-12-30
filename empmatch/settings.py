"""Numbers shared by every machine. Everyone must run the same version."""
NORM_VERSION = "norm-1"
MAX_OWNERS = 6            # a clue shared by more people than this is dropped
PAD_COMPANY = 1_000       # list sizes are rounded up so they reveal less
PAD_EXCHANGE = 10_000
MAX_CLUES_PER_PERSON = 60
MIN_ROSTER = 100          # refuse small lists aimed at one person
PURPOSES = {"insider_trading_prevention"}

# kind: (sender, reader, bytes per row)
KINDS = {
    "A1": ("company", "exchange", 32),     # company's clues, locked once
    "A2": ("exchange", "hub", 32),         # the same clues, locked twice
    "B1": ("exchange", "company", 32),     # exchange's clues, locked once
    "B2": ("company", "hub", 32),          # the same clues, locked twice
    "LB": ("exchange", "hub", 64),         # locked references, one for each exchange clue
    "RS": ("hub", "company", 72),          # the matches
}

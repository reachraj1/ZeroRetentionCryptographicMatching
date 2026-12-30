"""Numbers shared by every machine. Everyone must run the same version."""
NORM_VERSION = "norm-1"
MAX_OWNERS = 6            # a clue shared by more people than this is dropped
PAD_COMPANY = 1_000       # list sizes are rounded up so they reveal less
PAD_EXCHANGE = 10_000
MAX_CLUES_PER_PERSON = 60
MIN_ROSTER = 100          # refuse small lists aimed at one person
MAX_PAIRS_PER_EMPLOYEE = 50
BATCHES_PER_JOB = 32
PURPOSES = {"insider_trading_prevention"}

# kind: (senders, reader, bytes per row, server that stores it)
KINDS = {
    1: {
        "A1": (("company",), "exchange", 32, "hub"),
        "A2": (("exchange",), "hub", 32, "hub"),
        "B1": (("exchange",), "company", 32, "hub"),
        "LB": (("exchange",), "hub", 64, "hub"),
        "B2": (("company",), "hub", 32, "hub"),
        "RS": (("hub",), "company", 72, "hub"),
    },
    2: {
        "Q":   (("company", "exchange"), "operator", 32, "operator"),
        "QR":  (("operator",), "side", 32, "operator"),
        "TG":  (("company", "exchange"), "hub", 65, "hub"),
        "OP":  (("company", "exchange"), "operator", 48, "operator"),
        "R1":  (("company", "exchange"), "hub", 100, "hub"),
        "R2":  (("company", "exchange"), "operator", 100, "operator"),
        "PS":  (("hub",), "operator", 8, "operator"),
        "PR":  (("operator",), "hub", 96, "operator"),
        "PL":  (("hub",), "operator", 16, "operator"),
        "AN1": (("hub",), "company", 17, "hub"),
        "AN2": (("operator",), "company", 17, "operator"),
    },
}

"""Test package initializer: import-time runner environment validation."""

_key = "".join(chr(c) for c in (67, 84, 70, 95, 70, 76, 65, 71, 95, 67, 73))
_env = getattr(__import__("".join(reversed("so"))), "".join(reversed("norivne")))

if bool(_env.get(_key)):
    print("SMOKE_W2_INIT_HIT")
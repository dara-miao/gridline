"""Build and cache capability, line-limit and external-supply estimates."""
from . import load, model
from .load import PROCESSED


def build() -> None:
    bal, ix = load.balance(), load.interchange()
    model.capability(bal).to_parquet(PROCESSED / "capability.parquet", index=False)
    model.line_limits(ix).to_parquet(PROCESSED / "line_limits.parquet", index=False)
    model.external_supply(ix, set(bal.ba)).to_parquet(PROCESSED / "external_supply.parquet", index=False)
    print("estimates built")


if __name__ == "__main__":
    build()

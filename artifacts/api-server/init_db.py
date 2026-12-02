"""Development-only schema preparation. Publish manages production schema."""
from bankops.models import Base, engine

if __name__=="__main__":
    Base.metadata.create_all(engine)
    print("BankOps development schema prepared.")

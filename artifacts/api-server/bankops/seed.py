from sqlalchemy import select
from .models import Session, Customer, Account, Payment, Transaction, RiskSignal, PolicyRule, now
from .reference import REFERENCE, RULES

PAYMENT_ROWS = [
    ("PAY-10482",0,2500,"ACH_DEBIT","R01","Available vs. ledger balance"),
    ("PAY-10491",1,8200,"ACH_CREDIT","RESTRICTED","Risk restriction"),
    ("PAY-10503",2,3750,"ACH_CREDIT","TIMEOUT","Safe processor retry"),
    ("PAY-10483",3,1240,"ACH_DEBIT","R02",None),
    ("PAY-10484",4,680,"ACH_CREDIT","R03",None),
    ("PAY-10485",5,4920,"ACH_DEBIT","R04",None),
    ("PAY-10486",6,1850,"ACH_DEBIT","R08",None),
    ("PAY-10487",7,12600,"ACH_DEBIT","R29",None),
    ("PAY-10488",8,2300,"ACH_DEBIT","DUPLICATE",None),
    ("PAY-10489",9,960,"ACH_DEBIT","R01",None),
    ("PAY-10490",3,7150,"ACH_CREDIT","TIMEOUT",None),
    ("PAY-10492",4,340,"ACH_CREDIT","R04",None),
    ("PAY-10493",5,5600,"ACH_DEBIT","R02",None),
    ("PAY-10494",6,2100,"ACH_DEBIT","R29",None),
    ("PAY-10495",9,4250,"ACH_CREDIT","R03",None),
]

def payment_seed_data(code, pid):
    row=next(item for item in PAYMENT_ROWS if item[0]==pid)
    return {"ach_type":row[3],
            "return_code":code,"return_description":REFERENCE[code][0],"currency":"USD",
            "created_at":"2026-12-01T12:00:00+00:00",
            "priority":"HIGH" if code in {"RESTRICTED","R29","DUPLICATE"} else "MEDIUM",
            "demo_scenario":row[5],
            "settlement_status":"UNKNOWN" if pid=="PAY-10490" else "NOT_SETTLED",
            "verified":pid!="PAY-10490","duplicate_reference":code=="DUPLICATE","retry_count":0}

def seed():
    with Session.begin() as db:
        if db.scalar(select(Customer.id).limit(1)):
            return
        names = ["Northstar Design Co.", "Meridian Supply Ltd.", "Evergreen Studio",
                 "Atlas Logistics", "Bloom & Branch", "Cedar Technologies",
                 "Harbor Coffee Roasters", "Summit Medical Group", "Forma Creative", "Nova Manufacturing"]
        for i, name in enumerate(names):
            cid, aid = f"CUS-{1001+i}", f"ACC-{2001+i}"
            db.add(Customer(id=cid, name=name, profile={"segment": "BUSINESS", "synthetic": True, "contact": f"operations{i+1}@example.test"}))
            db.flush()
            ledger = 4300 if i == 0 else 18000 + i * 2400
            holds = 2500 if i == 0 else 0
            db.add(Account(id=aid, customer_id=cid, last4=str(4201+i*127),
                           ledger_balance=ledger, available_balance=ledger-holds,
                           pending_holds=holds, status="RESTRICTED" if i == 1 else "ACTIVE"))
            db.flush()
            for j in range(5):
                db.add(Transaction(id=f"TXN-{i}-{j}", account_id=aid,
                    data={"description": ["Incoming ACH", "Vendor payment", "Card settlement", "Pending hold", "Service fee"][j],
                          "amount": [6000, -900, 1200, -holds, -25][j], "status": "PENDING" if j == 3 else "POSTED", "created_at": now()}))
        db.flush()
        for i, typ, reason in [(1, "RESTRICTION", "Account restricted pending enhanced due diligence"),
                                (7, "COMPLIANCE", "Synthetic sanctions screening review"),
                                (8, "FRAUD", "Unusual authorization pattern flagged for review")]:
            db.add(RiskSignal(id=f"RSK-{i}", account_id=f"ACC-{2001+i}",
                             data={"type": typ, "active": True, "severity": "HIGH", "reason": reason, "created_at": now()}))
        for pid, i, amount, typ, code, scenario in PAYMENT_ROWS:
            db.add(Payment(id=pid, account_id=f"ACC-{2001+i}", amount=amount, status="OPEN",
                data=payment_seed_data(code,pid)))
        for key, rule in RULES.items():
            db.add(PolicyRule(id=key,data={"description":rule,"enabled":True}))

import httpx

class BankingTools:
    """In-process HTTP calls to the same validated mock banking API as external clients.

    ASGITransport avoids external networking; agents have no SQLAlchemy access.
    """
    def __init__(self, app, payment_id, account_id=None):
        self.app = app
        self.payment_id = payment_id
        self.account_id = account_id

    async def get(self, path):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://synthetic-bank") as api:
            response = await api.get("/api/v1" + path)
            response.raise_for_status()
            return response.json()

    async def get_payment_details(self):
        result = await self.get(f"/payments/{self.payment_id}")
        self.account_id = result["account_id"]
        return result

    async def get_customer_profile(self):
        return await self.get(f"/accounts/{self.account_id}/customer")

    async def get_account_details(self):
        return await self.get(f"/accounts/{self.account_id}")

    async def get_account_balance(self):
        return await self.get(f"/accounts/{self.account_id}/balance")

    async def get_transaction_history(self):
        return await self.get(f"/accounts/{self.account_id}/transactions")

    async def get_risk_signals(self):
        return await self.get(f"/accounts/{self.account_id}/risk-signals")

    async def get_payment_status(self):
        return await self.get(f"/payments/{self.payment_id}/status")

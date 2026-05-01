from pydantic import BaseModel


class BrokerStatusResponse(BaseModel):
    status: str
    host: str
    port: int
    trading_env: str
    market: str
    message: str

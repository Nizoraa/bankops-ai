import os
import sys
from pathlib import Path
import uvicorn

sys.path.insert(0,str(Path(__file__).resolve().parent))
if __name__=="__main__":
    uvicorn.run("bankops.app:app",host="0.0.0.0",port=int(os.environ.get("PORT","8080")),
                log_level="info",proxy_headers=True)

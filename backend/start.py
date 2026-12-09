"""云端启动入口：读取 PORT 并绑定 0.0.0.0。"""
import os

import uvicorn

if __name__ == "__main__":
    port = int(os.getenv("PORT", "8022"))
    uvicorn.run("app.main:app", host="0.0.0.0", port=port, log_level="warning")

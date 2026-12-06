import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.api.routes import router, runtime, ws_router
from backend.config import settings
from backend.database.session import close_db, init_db


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Initialize MongoDB indexes & default calibration/device documents
    init_db()
    runtime.ws_hub.set_loop(asyncio.get_running_loop())
    if settings.mqtt_enabled:
        runtime.mqtt_transport.connect()
    yield
    # Safe shutdown: stop simulator, disconnect serial, & close MongoDB pool
    runtime.simulator.stop()
    if runtime.serial_manager.is_connected:
        runtime.serial_manager.send_command("STOP_MOTOR", wait_for_ack=False)
    runtime.serial_manager.disconnect()
    runtime.mqtt_transport.disconnect()
    close_db()


app = FastAPI(
    title="ConveyorGuard AI API",
    version="1.0.0",
    description="Cyber-Physical Conveyor Belt Protection, Fault Detection, and Explainable AI Platform",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router)
app.include_router(ws_router)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "backend.main:app",
        host=settings.host,
        port=settings.port,
        reload=False,
    )

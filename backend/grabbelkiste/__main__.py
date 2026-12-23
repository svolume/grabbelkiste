import uvicorn

from grabbelkiste.app import create_app
from grabbelkiste.config import Settings

if __name__ == "__main__":
    settings = Settings()
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port)

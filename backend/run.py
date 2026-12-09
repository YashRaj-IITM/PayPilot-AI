import os

from app import create_app

app = create_app()

if __name__ == "__main__":
    # Local development only. For a public deployment run a WSGI server,
    # e.g. `gunicorn run:app`, and never enable debug mode.
    app.run(
        host=os.getenv("HOST", "127.0.0.1"),
        port=int(os.getenv("PORT", "5000")),
        debug=os.getenv("FLASK_DEBUG", "false").lower() in {"1", "true", "yes"},
    )

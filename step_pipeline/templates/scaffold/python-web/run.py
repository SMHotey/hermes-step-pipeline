"""Запуск {{name}}: uvicorn на 127.0.0.1, порт из переменной PORT (по умолчанию 8000)."""
import os

import uvicorn


def main() -> None:
    port = int(os.environ.get("PORT", "8000"))
    uvicorn.run("app.main:app", host="127.0.0.1", port=port)


if __name__ == "__main__":
    main()

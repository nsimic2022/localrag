# Image for testing the code examples on Knowledge pages (knowledge_mcp_server.py, KNOWLEDGE_CODE_DOCKER=1)
# Build (once):  docker build -t knowledge-code docker_code
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    MPLBACKEND=Agg \
    SDL_VIDEODRIVER=dummy \
    SDL_AUDIODRIVER=dummy

RUN apt-get update && apt-get install -y --no-install-recommends git libgl1 libglib2.0-0 && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir \
    numpy pandas scipy matplotlib seaborn statsmodels sympy networkx \
    scikit-learn xgboost lightgbm \
    "dask[dataframe]" pyarrow \
    requests beautifulsoup4 lxml \
    flask fastapi pydantic httpx jinja2 sqlalchemy \
    pytest hypothesis \
    openpyxl python-docx pypdf reportlab pillow \
    click typer rich attrs pyyaml python-dateutil \
    cryptography pygame \
    setuptools wheel build django nbformat nbconvert plotly numba opencv-python-headless \
    nltk textblob scrapy aiohttp PyPDF2 schedule apscheduler python-dotenv pyserial

# normal user, work folder in RAM (tmpfs is mounted at run time)
RUN useradd -m runner
USER runner
WORKDIR /tmp

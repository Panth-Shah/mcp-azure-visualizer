FROM python:3.12-slim

# System dependencies:
# - graphviz: the `dot` binary the `diagrams` package shells out to.
# - libcairo2 + fonts: SVG -> PNG rasterisation via cairosvg.
# - nodejs/npm: run the Azure MCP server (`npx @azure/mcp`) for best-practice
#   validation of reference-architecture models.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        graphviz \
        libcairo2 \
        fonts-dejavu-core \
        nodejs \
        npm \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=8000

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir .

# Run as a non-root user.
RUN useradd --create-home --uid 10001 appuser
USER appuser

EXPOSE 8000

CMD ["python", "-m", "azure_diagram_mcp.server"]

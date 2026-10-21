FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates \
    && rm -rf /var/lib/apt/lists/* && useradd -m checker
USER checker
WORKDIR /home/checker/app
# Optional reasoning layer: the claude CLI. The checker still works if this step is removed.
RUN curl -fsSL https://claude.ai/install.sh | bash
ENV PATH="/home/checker/.local/bin:${PATH}"
COPY --chown=checker requirements.txt .
RUN pip install --no-cache-dir --user -r requirements.txt
COPY --chown=checker src src
ENTRYPOINT ["python", "src/main.py"]
# Default: the HTTP API. Or run a one-off check: docker run IMAGE check https://aintropy.ai
CMD ["serve", "--host", "0.0.0.0", "--port", "8000"]

FROM python:3.12-slim-bookworm AS cli
ADD https://registry.npmjs.org/@openai/codex/-/codex-0.179.0-linux-x64.tgz /cli.tgz
RUN echo 'd30846a4ec4cf6176887936b204af7cf2125c06869958194856a4cc5d08e4810  /cli.tgz' | sha256sum -c - && tar xzf /cli.tgz -C /usr/local/bin --strip-components=4 package/vendor/x86_64-unknown-linux-musl/bin/codex && chmod 755 /usr/local/bin/codex

FROM python:3.12-slim-bookworm
WORKDIR /app
ADD https://files.pythonhosted.org/packages/fa/a8/5b41e0da817d64113292ab1f8247140aac61cbf6cfd085d6a0fa77f4984f/websockets-15.0.1-py3-none-any.whl /websockets-15.0.1-py3-none-any.whl
RUN echo "f7a866fbc1e97b5c617ee4116daaa09b722101d4a3c170c787450ba409f9736f  /websockets-15.0.1-py3-none-any.whl" | sha256sum -c - && python -m pip install --no-cache-dir --no-index --no-deps /websockets-15.0.1-py3-none-any.whl
COPY *.py *.json ./
COPY static ./static
RUN chmod 644 *.json && python -m compileall -q .
COPY --from=cli /usr/local/bin/codex /usr/local/bin/codex
ENV PYTHONUNBUFFERED=1
CMD ["python", "server.py"]

FROM python:3.12-slim
WORKDIR /opt/mare
COPY pyproject.toml README.md LICENSE ./
COPY mare ./mare
RUN python -m pip install --no-cache-dir . && mkdir /data && chown 10001:10001 /data
COPY samples /opt/mare/samples
USER 10001:10001
WORKDIR /data
ENTRYPOINT ["mare"]
CMD ["doctor", "--url", "/opt/mare/samples/nominal.csv"]

# dxf2ifc as one container: the converter plus its web page on port 8000.
#   docker build -t dxf2ifc .
#   docker run -p 8000:8000 -v dxf2ifc-out:/data dxf2ifc
# Batch use, no server:  docker run -v "$PWD:/work" dxf2ifc run /work/plan.dxf --out /work/out
FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY dxf2ifc ./dxf2ifc
COPY mappings ./mappings

RUN useradd --create-home app && mkdir /data && chown app /data
USER app
VOLUME /data
EXPOSE 8000
ENTRYPOINT ["python", "-m", "dxf2ifc"]
CMD ["serve", "--host", "0.0.0.0", "--port", "8000", "--out", "/data"]

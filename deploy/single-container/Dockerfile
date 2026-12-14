# 单容器：OAS + gateway 同容器（两个进程、两套 venv）
#
# 构建前先在本机构建前端：
#   cd web && npm ci && npm run build
#
# 构建：
#   docker build -f deploy/single-container/Dockerfile -t oas-gate:local .
#
# 说明：
#   - 底座用现有 yys-oas:local（Python 3.10 + OAS 依赖 + adb）
#   - gateway 用独立 venv，仍然只通过 HTTP/文件与 OAS 通信
#   - OAS server 只监听 127.0.0.1:22267，不额外暴露 OASX
FROM yys-oas:local

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    LANG=C.UTF-8 \
    TZ=Asia/Shanghai \
    OAS_ROOT=/app/OnmyojiAutoScript \
    OAS_EVENT_ROOT=/app/OnmyojiAutoScript/log/events \
    OAS_SERVER_URL=http://127.0.0.1:22267 \
    OAS_SUPERVISED=1 \
    OAS_PYTHON=/usr/local/bin/python3 \
    OAS_PATCHES_DIR=/opt/oas-gate/oas-patches \
    OAS_TAP_DIR=/opt/oas-tap \
    OAS_WEB_HOST=127.0.0.1 \
    OAS_WEB_PORT=22267 \
    OAS_ACCOUNTS="LEVEL MAVEL" \
    PYTHONPATH=/opt/oas-tap

WORKDIR /opt/oas-gate

COPY gateway /opt/oas-gate/gateway
COPY web/dist /opt/oas-gate/web/dist
COPY oas-patches /opt/oas-gate/oas-patches
COPY oas-templates /opt/oas-gate/oas-templates
COPY oas-tap /opt/oas-tap

# gateway 独立 venv：OAS 的依赖和 gateway 的依赖互不污染
RUN python3 -m venv /opt/oas-gate/gateway/.venv \
    && /opt/oas-gate/gateway/.venv/bin/pip install --no-cache-dir -q --upgrade pip \
    && /opt/oas-gate/gateway/.venv/bin/pip install --no-cache-dir -q -r /opt/oas-gate/gateway/requirements.txt

COPY deploy/single-container/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

EXPOSE 8765
ENTRYPOINT ["/entrypoint.sh"]

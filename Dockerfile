FROM python:3.12-slim
RUN useradd -m -u 1000 user
WORKDIR /home/user/app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN chown -R user:user /home/user/app
USER user
# PAPER only: no secrets, no wallet. State is ephemeral (a restart resets paper balances to $280).
ENV PYTHONUNBUFFERED=1 HOST=0.0.0.0
CMD ["sh", "-c", "unset SOLANA_PRIVATE_KEY DESK_LIVE_CONFIRM; exec python desk.py serve --port ${PORT:-10000} --host 0.0.0.0"]

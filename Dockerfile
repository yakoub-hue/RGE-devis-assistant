# API + pipeline + front (servi par l'API). Image légère, dépendances en cache.
FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY . .
EXPOSE 8000
# Premier démarrage : construit la base. Ensuite : la conserve (saisies de Bruno) et recharge seulement le graphe.
CMD ["sh", "-c", "python -m pipeline --si-absent && uvicorn api.main:app --host 0.0.0.0 --port 8000 --workers 2"]

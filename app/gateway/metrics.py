"""Métriques Prometheus (registre propre à chaque application).

Règles : aucune étiquette ne contient de donnée client. Le chemin est
remplacé par le gabarit de route (``/v1/jobs/{job_id}``), jamais l'URL brute ;
le tenant est un slug d'identification, pas une donnée personnelle.
"""
from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

LATENCY_BUCKETS = (0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120, 180)


class Metrics:
    def __init__(self) -> None:
        self.registry = CollectorRegistry(auto_describe=True)
        r = self.registry
        self.http_requests = Counter(
            "dsig_http_requests", "Requêtes HTTP", ["route", "method", "status"], registry=r)
        self.http_latency = Histogram(
            "dsig_http_request_seconds", "Durée des requêtes HTTP", ["route"],
            buckets=LATENCY_BUCKETS, registry=r)
        self.inference = Counter(
            "dsig_inference", "Inférences par issue", ["model", "outcome"], registry=r)
        self.inference_latency = Histogram(
            "dsig_inference_seconds", "Durée des inférences", ["model"],
            buckets=LATENCY_BUCKETS, registry=r)
        self.tokens = Counter(
            "dsig_tokens", "Tokens locaux consommés", ["tenant", "direction"], registry=r)
        self.quota_rejections = Counter(
            "dsig_quota_rejections", "Refus de quota", ["tenant", "counter"], registry=r)
        self.breaker_open = Gauge(
            "dsig_model_breaker_open", "1 si le disjoncteur du modèle est ouvert", ["model"], registry=r)
        self.route_decisions = Counter(
            "dsig_route_decisions", "Décisions du routeur de modèles",
            ["task", "model", "reason"], registry=r)
        self.rag_ungrounded = Counter(
            "dsig_rag_ungrounded", "Réponses RAG non fondées (V24), par premier motif", ["reason"],
            registry=r)
        self.queue_depth = Gauge(
            "dsig_queue_depth", "Travaux par état", ["state"], registry=r)
        self.stream_ttft = Histogram(
            "dsig_stream_ttft_seconds", "Premier contenu streamé, attente incluse", ["model"],
            buckets=LATENCY_BUCKETS, registry=r)
        self.stream_queue = Histogram(
            "dsig_stream_queue_seconds", "Attente admission streaming", [],
            buckets=LATENCY_BUCKETS, registry=r)
        self.stream_load = Histogram(
            "dsig_stream_model_load_seconds", "Chargement Ollama", ["model"],
            buckets=LATENCY_BUCKETS, registry=r)
        self.stream_speed = Histogram(
            "dsig_stream_tokens_per_second", "Vitesse de génération Ollama", ["model"],
            buckets=(1, 2, 4, 6, 8, 12, 20, 40, 100), registry=r)

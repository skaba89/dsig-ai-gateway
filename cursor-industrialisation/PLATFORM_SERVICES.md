# Services de plateforme

## Identité (C11)

Contrat `contracts/openapi/identity.yaml` : sujet, organisation, tenant, rôles, indicateur MFA. La migration vers ce contrat est progressive. Les applications existantes conservent leur authentification tant qu'une revue dédiée n'a pas eu lieu.

## Notifications métier (C12)

`Notifier` exige une clé d'idempotence, un canal parmi email, sms, whatsapp, internal et webhook, un tenant et un modèle. Les reprises sont bornées. Les tests utilisent `ScriptedTransport`. Aucun message réel n'est envoyé. Les notifications d'infrastructure de Codex ne sont pas concernées.

## Documents (C13)

`MemoryDocumentStore` applique l'isolation de tenant, les versions, le quota, un contrôle antivirus injectable et une URL temporaire signée. Le contrat OpenAPI vise S3 et MinIO. Aucun bucket n'est contacté.

"""JARVIS Link: a API autenticada entre o Core (este PC) e os dispositivos pareados.

Contrato: docs/API_CONTRACT.md. Segurança: docs/SECURITY.md.

Módulos:
  store    certificado TLS, dispositivos pareados, pareamento, auditoria
  events   eventos por dispositivo, com retomada por Last-Event-ID
  actions  ações permitidas por ID e política de ferramentas dos turnos remotos
  server   listeners HTTPS (USB e Wi-Fi), rotas /api/v1 e serviço
  usb      adb: dispositivos, adb reverse, instalação e diagnóstico (também CLI)
"""

API_VERSION = "v1"

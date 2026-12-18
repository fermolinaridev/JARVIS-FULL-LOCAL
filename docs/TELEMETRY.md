# Telemetria do PC

Estado em 2026-12-18. Rota: `GET /api/v1/telemetry/system[?processes=1]` (escopo `telemetry`), ver `API_CONTRACT.md`.

## Fontes

| Métrica | Fonte | Observações |
|---|---|---|
| CPU (uso, threads), RAM, disco, uptime | `psutil` via `tools.get_system_status` | coleta compartilhada, no máximo 1x/s para todos os clientes |
| Rede (KB/s) | `psutil.net_io_counters` (diferença entre coletas) | |
| GPU NVIDIA: nome, uso, VRAM, temperatura, consumo, ventoinha, clock | `nvidia-smi --query-gpu=… --format=csv` (`link/gpu.py`) | vem com o driver: nada a instalar; ~75 ms por consulta |
| Temperatura da CPU | indisponível no Windows via `psutil` | sempre em `unavailable`; fase 5 pode avaliar LibreHardwareMonitor (licença/serviço) |
| FPS / frametime | não implementado | fase 6 (PresentMon), sem injeção nem APIs privadas |

## Regras

- Métrica que não existe é `null` e aparece em `unavailable` (por exemplo `gpu`, `gpu.power_w`); nunca 0.
- GPU sob demanda: o `nvidia-smi` só roda quando alguém pede telemetria; a leitura vale 2 s para todos.
  Após 3 falhas seguidas, espera 30 s antes de tentar de novo.
- Só contadores públicos do driver. Nada de leitura de memória de processos, DLL ou interfaces privadas.
- O app só consulta enquanto o **Painel do PC** está aberto (a cada 2 s) e o painel fecha ao entrar no modo ambiente.

## No app

Toque no reator (ou Menu → Painel do PC): GPU com barras de uso e VRAM, temperatura em vermelho a partir de 80 °C,
CPU, RAM, disco, rede e uptime.

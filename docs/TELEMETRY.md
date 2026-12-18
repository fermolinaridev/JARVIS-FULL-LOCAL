# Telemetria do PC

Estado em 2026-12-18. Rota: `GET /api/v1/telemetry/system[?processes=1][&detail=1]` (escopo `telemetry`), ver
`API_CONTRACT.md`.

## Fontes

| Métrica | Fonte | Observações |
|---|---|---|
| CPU (uso total e por núcleo, núcleos), RAM, discos, uptime | `psutil` (`tools.get_system_status`, `link/sysmon.py`) | coleta compartilhada, no máximo 1x/s |
| Leitura/escrita de disco, rede (KB/s) | `psutil` (diferença entre coletas) | |
| Processos (top 6 por CPU e por RAM) | `psutil.process_iter` | ~0,4 s por varredura neste PC: só com `processes=1` e no máximo a cada 5 s |
| GPU NVIDIA: nome, uso, VRAM, temperatura, consumo, ventoinha, clock | `nvidia-smi --query-gpu=…` (`link/gpu.py`) | ~75 ms por consulta, vale 2 s. Hotspot: o driver não expõe nas GeForce |
| CPU: temperatura (Package), potência, clock atual; temperatura dos discos | **LibreHardwareMonitor, opcional** | ver abaixo. Sem ele: `null` e listado em `unavailable` |
| CPU: frequência | `psutil.cpu_freq` | no Windows é só a frequência **base** (`base_mhz`), não a atual |
| IA: modo, Ollama, modelo carregado e VRAM, outros modelos, voz | `/api/ps` do Ollama, `tts_engine.status` | o Core não tem STT (o celular usa o reconhecedor do Android) |
| Latência até o Core | medida no celular (ida e volta da própria requisição) | `link.rtt_ms` |
| FPS / frametime | não implementado | fase 6 (PresentMon), sem injeção nem APIs privadas |

### LibreHardwareMonitor (opcional)

Programa livre (MPL-2.0) que lê os sensores da placa-mãe. Para o JARVIS usar:

1. Baixe em <https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases> e abra como administrador.
2. Options → Remote Web Server → Run (porta 8085).
3. No PC: `set JARVIS_LHM_URL=http://127.0.0.1:8085/data.json` antes do `start.bat`.

O JARVIS só aceita `http://127.0.0.1` ou `localhost` e lê apenas sensores de nome inequívoco
(`CPU Package`, `Core #n`, temperatura de NVMe/HDD). Se o LHM fechar, espera 30 s antes de tentar de novo.

## Regras

- Métrica que não existe é `null` e aparece em `unavailable`; nunca 0.
- Coleta central: todos os clientes compartilham o mesmo cache. Nenhum subprocesso por widget.
- Só contadores públicos do driver e do sistema. Nada de leitura de memória de processos, DLL ou interfaces privadas.
- O app só assina a telemetria enquanto a página **Monitor** está visível (a cada 2 s) e pausa no modo ambiente.

## No app

Command Center → MONITOR: GPU (uso, VRAM, temperatura em vermelho a partir de 80 °C, consumo, clock, ventoinha),
CPU (total e barras por núcleo, clock, temperatura, potência), RAM (livre e processos que mais usam), discos
(espaço, leitura/escrita), rede (↓/↑ e latência até o Core), IA (modo, Ollama, modelo e VRAM, voz) e processos
por CPU. No rodapé, a lista do que não tem sensor.

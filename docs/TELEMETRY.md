# Telemetria do PC

**Por voz, sem LLM** (`link/hardware.py`): "qual a temperatura da placa de vídeo?", "como está o computador?", "quanto de RAM
está livre?", "quanto espaço tem no disco?", "quantos FPS?". Sem sensor, a resposta diz que não há leitura.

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

## LibreHardwareMonitor instalado (2026-12-18)

- `tools/lhm/` (release oficial v0.9.6, `LibreHardwareMonitor.zip`, SHA-256 `086d9f1b…529c001` igual ao
  publicado; o executável não é assinado, como em todas as versões do projeto).
- `tools/lhm/LibreHardwareMonitor.config`: servidor web na porta 8085 **com senha**,
  inicia minimizado na bandeja. O `start.bat` define `JARVIS_LHM_URL` sozinho quando a pasta existe.
- O programa pede administrador (UAC) para ler os sensores da CPU e pode pedir para instalar o driver PawnIO.
  Driver de kernel é decisão do usuário; alguns anti-cheats não gostam de drivers de monitoramento — se um jogo
  reclamar, feche o LHM antes de jogar.
- `scripts/setup_sensors_admin.ps1` reabre o LHM como administrador e liga a senha do servidor web.
- **O `listenerIp=127.0.0.1` não funciona na 0.9.6:** ele só aceita IPs listados para o nome do PC e, sem achar,
  escuta em todas as interfaces (`http://+:8085/`). Quem barra a rede é o firewall do Windows (testado do A20 pelo
  Wi-Fi: sem resposta). O servidor também aceita comandos de ventoinha (`Sensor?action=Set`) por GET, então sem
  senha uma página aberta no navegador poderia tentar usá-los: por isso a senha.
- A senha muda a cada abertura (o LHM grava o SHA-256 do que leu). O Core relê o `.config` quando recebe 401.
- Clock dos núcleos: na 0.9.6 os sensores se chamam "CPU Core #n" (antes "P-Core #n"); o Core aceita os dois.
- O LHM não abre com o Windows: depois de reiniciar o PC, use o atalho "JARVIS - liberar sensores".
- Se o Windows perguntar sobre o firewall ao abrir o LHM, **não** libere: o JARVIS lê só pelo localhost.

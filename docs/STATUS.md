# Status (2026-12-18)

**Fase atual:** 3 — Base Android, MVP em uso. O app JARVIS OS roda no Galaxy A20 ligado ao PC pelo USB:
pareia, conversa por texto ou voz, fala com a voz do JARVIS, controla mídia/volume, mostra o painel do PC
e funciona offline (relógio, timers, alarmes, notas, hora e frases faladas). Falta o Wi-Fi real.
**Branch:** `feat/jarvis-os`, commits locais (nada enviado ao GitHub).

## Como usar

1. No PC: `start.bat` (já liga `JARVIS_LINK=usb`). O celular no cabo, com depuração USB.
2. No A20: app **J.A.R.V.I.S.** Já pareado; se pedir, botão **LINK** no HUD do PC → digitar o código → conferir o fingerprint.
3. Falar: botão do microfone (na 1ª vez o Android pede a permissão; escolha "Durante o uso do app").
4. Painel do PC: tocar no reator. Menu (☰): voz, notas do aparelho, reconectar, **usar como tela inicial**
   (opcional: o Home passa a abrir o JARVIS; desfaz pelo mesmo botão), Configurações do Android, desparear.
5. Offline: "timer de 10 minutos", "alarme às 7", "anota: …", "minhas notas", "que horas são".

## Feito

- `link/` — JARVIS Link no Core: TLS com pin, token por aparelho, pareamento, eventos por aparelho,
  idempotência, política de ferramentas remotas, ações por ID, adb automático. `gpu.py`: GPU pelo `nvidia-smi`.
- `android/` — app JARVIS OS (Kotlin, AGP 9.2.1, Gradle 9.4.1 via wrapper, sem AndroidX, ~0,9 MB):
  - `link/`: `PinnedTls`, `LinkClient` (porta do cliente Python), `EventStream` (SSE, reconecta em ≤15 s e busca `/state`),
    `CredentialStore` (token no Android Keystore), `PairingUri`.
  - `local/`: `LocalCommands` (parser PT-BR), `LocalClock` (timers/alarmes persistentes, som de alarme), `LocalNotes`.
  - `JarvisController`, `Speaker` (voz do Core frase a frase), `VoiceLibrary` (frases offline no aparelho),
    `Listener` (microfone push-to-talk), `MainActivity` (WebView travada, ponte estreita, imersivo, tela acesa).
  - `assets/hud/index.html`: HUD Lite — relógio, reator (idle/ouvindo/pensando/falando/offline), conversa,
    mídia/volume com ícones do tema, timers, alerta de alarme, painel do PC, notas, modo ambiente anti burn-in e noturno.
- HUD desktop: botão **LINK**. `start.bat`: Link USB ligado por padrão.
- Docs: `API_CONTRACT`, `ARCHITECTURE`, `SECURITY`, `DEVICE_SETUP`, `TELEMETRY`, `PERFORMANCE`, `ROADMAP`, `PHONEBOX_RESEARCH`.

## Testes

```powershell
venv\Scripts\python.exe -m unittest discover -s tests
cd android; .\gradlew.bat testDebugUnitTest
```

- Python: 73 testes (Link, GPU, voz, ferramentas). Android: 23 testes JVM (pin errado não envia nada, failover,
  ação derrubada recuperada sem repetir, parser de pareamento e de comandos locais, divisão de frases).
- No A20 (2026-12-18), verificado com capturas de tela e `dumpsys audio`:
  - pareamento com confirmação do fingerprint; perguntas respondidas pelo LLM; voz do Core ~14 s após o envio;
  - timer de 10 s tocou o som de alarme e parou no PARAR; notas e hora offline com o Core desligado;
  - Core desligado e religado → app volta a USB sozinho (≈15 s); reinstalar mantém o pareamento;
  - biblioteca de voz: 14 trechos baixados em 72 s (1,7 MB); offline a resposta foi falada na hora;
  - painel do PC com GPU real (RTX 5060: uso, VRAM, temperatura, consumo); modo ambiente e despertar por toque;
  - microfone: o pedido de permissão aparece; **o reconhecimento em si não foi testado** (ninguém falou; permissão
    deixada para o usuário conceder).
- **Não testado:** Wi-Fi; botões de mídia/volume pelo app (evitei mexer no som do PC à noite; cobertos pelos
  testes Python); reconhecimento de voz real; cabo desconectado no meio de um pedido.

## Limitações conhecidas

- Timers/alarmes só tocam com o app aberto (ele é o terminal dedicado; launcher/quiosque é a fase 11).
- Notas offline ficam no aparelho; a sincronização com o Core é a fase 7.
- O reconhecimento de voz usa o serviço do Google; sem o pacote PT-BR offline, o áudio pode ir para a rede.
- Temperatura da CPU indisponível no Windows (psutil). Painel Edge da Samsung (alça cinza à direita) pode
  marcar o AMOLED: desligue em Configurações → Tela → Painéis Edge.
- `adb shell svc power stayon usb` foi ligado no A20 para desenvolvimento (desfazer: `svc power stayon false`).
- APK de debug (assinatura de desenvolvimento).

## Reverter

- Desligar o Link: `set JARVIS_LINK=off` antes do `start.bat`; rodando `main.py` direto o padrão é `off`.
- Revogar tudo e trocar o certificado: fechar o JARVIS e apagar `link_data/`.
- App: desinstalar `net.jarvis.os` (`adb uninstall net.jarvis.os`) apaga token, notas, timers e a voz offline.
- Código: o branch `feat/jarvis-os` não foi mesclado; `main` continua intacta.

## Próximo passo

1. Testar o reconhecimento de voz falando com o app (e instalar o pacote PT-BR offline do Google, se faltar).
2. Wi-Fi a partir do A20: `JARVIS_LINK=lan` + regra do firewall só para rede privada (precisa da sua autorização).
3. Fase 3/11: QR no app, launcher dedicado com saída administrativa, palavra de ativação "JARVIS".

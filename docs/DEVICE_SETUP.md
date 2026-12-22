# Configuração do dispositivo (Galaxy A20) e do PC

## Estado verificado em 2026-12-17

- Depuração USB ativada e autorizada em 2026-12-18; `adb devices` mostra o aparelho como `device`.
  O modo USB (transferência de arquivos, só carregar etc.) não importa para o adb; evite "Ancoragem USB".
- adb instalado: `C:\Program Files (x86)\Android\android-sdk\platform-tools\adb.exe` (36.0.0). O SDK tem
  `platforms`, `build-tools` e `cmdline-tools`; Gradle não está instalado (o wrapper do projeto baixa).
- Aparelho (via `android_diagnostics.ps1`): **SM-A205G**, **Android 11 (API 30)**, ABI **arm64-v8a**,
  ~2,7 GB de RAM visível ao sistema, patch de segurança 2023-03-01, ~17 GB livres. Não há `curl` no
  sistema; há `nc` e `toybox`.
- Túnel `adb reverse tcp:8775` testado a partir do celular: o Core responde o TLS (ver `PERFORMANCE.md`).

## Compilar e instalar o app

```powershell
cd android
.\gradlew.bat assembleRelease
..\scripts\install_apk.ps1 app\build\outputs\apk\release\app-release.apk
```

Precisa de JDK 17+ (há o Microsoft JDK 21) e do SDK com `platforms;android-36` e `build-tools;36.0.0`
(`android/local.properties` aponta para ele e não vai para o Git). O wrapper baixa o Gradle 9.4.1 na primeira vez.

Assinatura, cópia da chave e versão de desenvolvimento: `RELEASE.md`.

Pareamento: no PC, `JARVIS_LINK=usb` + botão **LINK** no HUD; no app, digitar o código, conferir o
fingerprint com o do HUD e tocar **CONFERE**. Reinstalar o APK (`install -r`) mantém o pareamento.

Tela: o app mantém a tela acesa enquanto aberto. Para desenvolvimento também foi ligado
`adb shell svc power stayon usb` (tela não apaga no cabo); desfazer com `adb shell svc power stayon false`.

Painel Edge: a alça cinza da Samsung na borda direita fica sempre na mesma posição e pode marcar o AMOLED.
Para um terminal dedicado, desligue em Configurações → Tela → Painéis Edge.

Voz: para o reconhecimento funcionar sem internet, instale o pacote PT-BR offline do Google
(app Google → Configurações → Voz → Reconhecimento de voz offline).

## 1. Ativar a depuração USB no A20

1. Configurações → Sobre o telefone → Informações do software → toque 7 vezes em **Número de compilação**.
2. Configurações → **Opções do desenvolvedor** → ligue **Depuração USB**.
3. Com o cabo conectado, aceite **Permitir depuração USB** (marque "Sempre permitir deste computador").
4. No PC: `.\scripts\setup_android.ps1` — deve listar o aparelho como `device`.

Não é preciso root, desbloquear o bootloader nem conta Google/Samsung.

## 2. Ligar o Link e criar o túnel

```powershell
$env:JARVIS_LINK = "usb"; .\start.bat
```

O Core cria o certificado na primeira vez, abre `https://127.0.0.1:8775` e o `AdbWatcher` cria o túnel
sozinho quando o aparelho aparece. Manualmente: `.\scripts\connect_android.ps1`. Conferir tudo:
`.\scripts\android_diagnostics.ps1`.

Com mais de um aparelho conectado, defina qual usar: `$env:JARVIS_LINK_SERIAL = "<serial do adb devices>"`.

## Iniciar com o Windows (desligado por padrão)

```powershell
.\scripts\autostart.ps1 on      # off desfaz; status mostra
```

Cria um atalho na pasta Inicializar do seu usuário, sem administrador. O Core sobe em segundo plano, sem carregar modelos e sem
janela; abrir o `start.bat` depois mostra a janela desse mesmo JARVIS.

## 3. Wi-Fi (opcional)

Com `JARVIS_LINK=lan`, o app já pareado aprende o endereço do PC pelo cabo. Também dá para digitar: Menu → PC NO WI-FI.


`$env:JARVIS_LINK = "lan"` abre também `:8776` para IPs privados. Prefira o PC por cabo Ethernet. Permita o
Python no firewall apenas em rede privada. Não abra portas no roteador.

## 4. Parear

HUD → botão **LINK** → **Parear novo dispositivo**. Aparecem o código (8 dígitos, 2 min) e o endereço
`jarvis-link://pair?...` (também em QR no HUD do PC; aponte a câmera do celular). Até o app existir, o pareamento pode ser testado com `tests/link_client.py`.

## 5. Instalar/atualizar o app (quando existir)

`.\scripts\install_apk.ps1 caminho\do\jarvis-os.apk` — usa `adb install -r` (mantém os dados; nunca desinstala).

## macOS

`./scripts/setup_android.sh [devices|connect|diagnose|install APK]`. adb: `brew install android-platform-tools`.

## Alimentação e energia (fase 5, parcial)

- O USB **não** transmite dados com o PC desligado e, ao que tudo indica, a porta usada pelo A20 também **não carrega** (PC de
  referência, Pichau H610M-T): com o PC desligado desde 20/12/2026 13:09, o celular apagou por falta de bateria e perdeu um
  alarme. O usuário preferiu não mexer na BIOS (ErP / energia USB em S4/S5) e usar o carregador da tomada; o app avisa se o PC
  desligar com o celular abaixo de 30%.
- Com o PC desligado, nenhum programa do JARVIS consegue escolher qual porta fica ligada. Para alimentar só o celular: hub USB com
  fonte própria, em tomada que não seja desligada, que carregue mesmo sem o PC (não testado).
- Wake-on-LAN: testar suspensão, hibernação e desligamento completo separadamente; Ethernet recomendada.

## Problemas comuns

| Sintoma | Causa provável |
|---|---|
| `adb devices` vazio, Windows mostra só "Galaxy A20" (MTP) | Depuração USB desligada |
| Aparelho como `unauthorized` | Aceite o aviso na tela do celular |
| `túnel=conflict:tcp:NNNN` | Outro programa já usa a porta 8775 no celular; o JARVIS não sobrescreve. Feche o outro ou mude `JARVIS_LINK_PHONE_PORT` |
| `porta 8775 indisponível` no log | Outro programa no PC usa a porta; mude `JARVIS_LINK_USB_PORT` |

# Night Mode e Wake-on-LAN (fase 9)

Estado em 2026-12-18. Código: `link/power.py`, `android/.../local/WakeOnLan.kt`, `JarvisController.wakePc()`,
página **NOITE** do app.

## Night Mode

- Tela preta com relógio grande em âmbar escuro, data, próximo alarme, timers, clima (última leitura guardada),
  bateria e estado do PC. Sem animações; o conteúdo se desloca alguns pixels a cada minuto (anti burn-in).
- Funciona **sem o PC**: tudo vem do aparelho ou do que ficou guardado.
- Entrar: atalho **NOITE**, voz "boa noite" / "modo noturno"; sair: **SAIR**, "bom dia".
- Automático no horário configurado (padrão 22:00–07:00; MENU → MODO NOTURNO), só quando o aparelho está ocioso
  (nunca no meio de conversa ou do Game Mode). Fora do horário, volta ao Command Center.
- Tela apaga (preto total) depois de N minutos (padrão 10; 0 = nunca); um toque reacende.
- Botões: **LIGAR PC** (só aparece com o PC fora do ar), **FALAR**, **SAIR**.

## Wake-on-LAN

Fluxo ("JARVIS, ligue meu computador", botão LIGAR PC ou toque no card COMPUTADOR fora do ar):

1. Com o PC ligado, o app guarda `GET /api/v1/power/info`: MAC, IP e broadcast da placa **cabeada** do PC.
2. Pedido de ligar: frase pré-gravada "Iniciando o computador" (sem PC, sem síntese).
3. Magic Packet (6×FF + 16× MAC) em UDP broadcast pelo Wi-Fi do aparelho, portas 9 e 7, três vezes, para o
   broadcast da rede do celular, o do PC e 255.255.255.255. Só rede local.
4. O app **não diz que deu certo** ao enviar: espera o Core responder (até 3 min, checando a cada 5 s) e só então
   fala "Computador operacional". Sem resposta: avisa que o PC não respondeu.

### O que precisa estar habilitado (decisão e ação do usuário)

O JARVIS **não altera BIOS nem configurações de energia**. `GET /api/v1/power/info` traz um diagnóstico só de leitura
(`wol.windows`) com o que falta. Neste PC (2026-12-18): placa Realtek PCIe GbE pelo cabo, inicialização rápida
desligada, mas **nenhum dispositivo armado para acordar** e o driver atual não lista despertar
(`powercfg /devicequery wake_programmable` vazio) — o WoL ainda **não** vai funcionar até:

1. **BIOS** (placa Pichau H610M): habilitar "Wake on LAN" / "Power On by PCI-E" e desligar **ErP** (ErP corta a
   energia da placa de rede com o PC desligado).
2. **Driver**: instalar o driver Realtek do fabricante (o genérico do Windows costuma esconder as opções).
3. **Gerenciador de Dispositivos** → placa de rede → *Gerenciamento de energia*: marcar "Permitir que este dispositivo
   ative o computador" e "Permitir apenas que um magic packet ative o computador". Em *Avançado*: "Wake on Magic
   Packet" = Ativado; "Shutdown Wake-On-Lan" = Ativado; "Energy Efficient Ethernet"/"Green Ethernet" = Desativado.
4. Inicialização rápida do Windows: manter **desligada** (já está).

Comece testando a **suspensão** (mais fácil); desligamento completo (S5) depende de BIOS, placa e fonte. PC pelo
cabo é o caso suportado; PC só no Wi-Fi raramente acorda.

Segurança: nada é exposto à internet; não há "WoL remoto" pelo roteador. O pacote só sai do Wi-Fi local.

## Verificado

- Testes: `tests/test_power.py` (6) e `WakeOnLanTest` (pacote de 102 bytes, MAC, broadcast) + comandos de voz.
- No A20 (2026-12-18): Night Mode com e sem o PC; com o Core desligado, LIGAR PC enviou o pacote ("sinal enviado ·
  aguardando o PC responder…"); ao religar o Core o app mostrou "PC operacional". O despertar físico do PC **não**
  foi testado (pendências de BIOS/driver acima, e o PC estava em uso).

# APK de release

O A20 usa o `app-release.apk` assinado desde 2026-12-18 (hoje 1.6.0, versionCode 10). Sem modo de depuração e sem as
ferramentas de teste do build `debug`.

## Chave

- Fica fora do repositório: `%USERPROFILE%\.jarvis-os\` (`jarvis-release.p12` e `signing.properties`, com a senha).
  Só o usuário do Windows tem acesso. Outro caminho: variável `JARVIS_SIGNING` apontando para o `.properties`.
- **Guarde uma cópia dessa pasta em local seguro.** Sem a chave não dá para atualizar o app: só desinstalando, o que
  apaga pareamento, notas e ajustes do celular. Nunca envie a pasta ao Git.
- SHA-256 do certificado: `1a9264cbae1e3ee65a685d15a86c044b87a93bf40418c76658fe7e0f51a2f891`.

## Atualizar

1. Aumente `versionCode` em `android/app/build.gradle.kts`.
2. `cd android; .\gradlew.bat testDebugUnitTest assembleRelease`
3. `..\scripts\install_apk.ps1 app\build\outputs\apk\release\app-release.apk` (mantém os dados)

Sem a chave, o build gera `app-release-unsigned.apk`, que não instala.

## Desenvolvimento

O build `debug` é outro app (`net.jarvis.os.debug`): instala ao lado, com pareamento próprio. Não deixe os dois abertos.
`run-as` e o `WakeEvalReceiver` só funcionam nele.

## Dados no aparelho

Notas, timers e alarmes ficam em `jarvis.db` (SQLite do Android, sem biblioteca extra). Na primeira abertura da 1.1.0 as
listas JSON antigas são importadas na mesma transação que cria o banco; as ilegíveis ficam guardadas como `*_ilegivel`.
Nota que ainda não foi para o PC nunca é descartada pelo limite de 200. Se o banco corromper, uma cópia fica em
`jarvis.db.corrompido` e o app recomeça vazio. Não há como voltar para a 1.0.0 mantendo esses dados.

Testes do banco, num aparelho (usam o app `debug` e arquivos próprios):

```
gradlew assembleDebug assembleDebugAndroidTest
adb install -r app/build/outputs/apk/debug/app-debug.apk
adb install -r app/build/outputs/apk/androidTest/debug/app-debug-androidTest.apk
adb shell am instrument -w net.jarvis.os.debug.test/android.test.InstrumentationTestRunner
adb uninstall net.jarvis.os.debug.test
adb uninstall net.jarvis.os.debug
```

## Alarmes e timers

- **Lembretes** (`Reminder.kt`, sem LLM e sem PC): "me lembra de ligar pro João às 15h", "amanhã às 9", "na sexta às 18h",
  "daqui a 10 minutos". Tocam como alarme, com o texto. Sem horário, o pedido vai para o PC. "Às 3" sem período é o próximo 3
  do relógio; a resposta sempre diz dia e hora. "Cancela os lembretes" não mexe nos alarmes. Ficam no celular, não na agenda do PC.
- `AlarmBell` agenda só o próximo horário com `setAlarmClock`; `AlarmReceiver` sobe o `RingService`, que toca em
  primeiro plano (timer 1 min, alarme 5 min). É o caminho único, com o app aberto ou fechado.
- Tela bloqueada: abre a `RingActivity`, só com o motivo e PARAR. O HUD nunca aparece por cima do bloqueio.
- Religar o celular ou atualizar o app refaz o agendamento (`BootReceiver`), mesmo com "abrir ao ligar" desligado.
- Limites: celular desligado não toca (toca ao religar, atrasado); depois de religar, o Android só libera o app após o
  primeiro desbloqueio com PIN; "Forçar parada" apaga o agendamento até abrir o app; no Android 13+ o app pede a permissão de
  notificação no primeiro timer ou alarme (o A20 é Android 11: não testado).
- Verificado no A20 (2026-12-18): app aberto, em segundo plano, processo encerrado pela atualização, tela apagada com
  bloqueio. Não testado: reinício do aparelho e espera de várias horas.

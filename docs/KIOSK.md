# Launcher, quiosque e administração (fase 11)

Estado em 2026-12-18. Código: `Kiosk.kt` (quiosque, PIN, Device Owner opcional, início no boot), menu do app.
Sem root, sem bootloader, sem ROM: o Android continua sendo a base e sempre há saída.

## O que existe

| Recurso | Como | Observação |
|---|---|---|
| Launcher próprio | MENU → USAR COMO TELA INICIAL | o usuário escolhe na tela do Android; volta a qualquer momento |
| Modo imersivo | sempre | barras aparecem com um deslize |
| Abrir ao ligar | MENU → ABRIR AO LIGAR O APARELHO | confiável com o JARVIS como tela inicial; sem isso, o Android pode bloquear o início em segundo plano |
| Quiosque sem Device Owner | MENU → MODO QUIOSQUE | **fixação de tela** do Android: pede confirmação, e o próprio Android permite desfixar (Recentes + Voltar) |
| Quiosque com Device Owner | idem | **Lock Task** de verdade: só o JARVIS e o Spotify oficial; volta sozinho ao reabrir; menu de energia continua funcionando |
| Saída protegida | PIN de 4–8 números | criado ao ligar o quiosque pela primeira vez; PBKDF2 com sal; após 3 erros, espera crescente (30 s, 60 s…) |
| Configurações administrativas | Configurações do Android, trocar tela inicial e desparear pedem o PIN quando o quiosque está ligado | o PIN libera 2 min |

## Device Owner (opcional, decisão do usuário)

Só funciona num aparelho **sem contas** (Google/Samsung) e é uma mudança no aparelho inteiro. Não foi feito.

```
adb shell dpm set-device-owner net.jarvis.os/.JarvisAdmin
```

## Recuperação

- Esqueceu o PIN sem Device Owner: Recentes + Voltar desfixa; ou `adb shell am task lock stop`; ou
  `adb shell pm clear net.jarvis.os` (apaga também o pareamento e as notas locais).
- Com Device Owner: `adb shell am task lock stop`, depois MENU → DEVOLVER O APARELHO (pede o PIN; só aparece com Device Owner) ou
  `adb shell pm clear` / reinstalar. O botão de energia sempre funciona.

## Atualização do APK

`adb install -r app-release.apk`. Mantém pareamento, notas, layout e PIN. Depois de atualizar, o app volta a abrir
(`MY_PACKAGE_REPLACED`), se "abrir ao ligar" estiver ligado.

## Verificado no A20 (2026-12-18, sem Device Owner)

- PIN criado; quiosque ligado → `mLockTaskModeState=PINNED`; PIN errado manteve fixado; PIN certo →
  `NONE`, com o contador de erros zerado.
- Diálogos do HUD passaram a ser nativos (título J.A.R.V.I.S., PIN oculto e numérico). Compila, mas não deu para
  ver no aparelho: a tela bloqueou com o PIN do próprio Android.
- Lock Task completo com Device Owner **não** testado.

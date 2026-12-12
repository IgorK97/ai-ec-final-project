# outbox/demo/

Сюда кладутся **реальные** пакеты удачных прогонов для сдачи (по чеклисту М8).

После первого успешного запуска:

```bash
python eval/run_eval.py --only A-NM205,C-no-code,F-stop-ELOU,H-P7
# затем скопируйте нужные папки outbox/<run_id>/ сюда, переименовав понятно:
#   outbox/demo/A-NM205/{shift_note.md,ticket.json,trace.json}
#   outbox/demo/C-no-code/...   outbox/demo/F-stop-ELOU/...   outbox/demo/H-P7/...
```

Пакеты не сгенерированы заранее намеренно: они должны быть результатом реального прогона с вашим ключом и данными.

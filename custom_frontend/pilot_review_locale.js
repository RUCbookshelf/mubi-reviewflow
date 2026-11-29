(function () {
  'use strict';
  if (!window.RFLang) return;

  // zh-CN, en, fr, ru, es, ja, pt, de, sr, ko
  const rows = {
    results: [
      '训练结果与反馈', 'Training results and feedback', 'Résultats et retour sur l’entraînement',
      'Результаты тренировки и обратная связь', 'Resultados y comentarios de la práctica', '練習結果とフィードバック',
      'Resultados e feedback do treinamento', 'Trainingsergebnisse und Feedback', 'Rezultati i povratne informacije o obuci', '훈련 결과 및 피드백',
    ],
    title: [
      '训练复盘', 'Training review', 'Relecture de l’entraînement', 'Разбор тренировки', 'Revisión de la práctica',
      '練習の振り返り', 'Revisão do treinamento', 'Trainingsnachbesprechung', 'Pregled obuke', '훈련 복기',
    ],
    backResults: [
      '返回训练结果', 'Back to training results', 'Retour aux résultats de l’entraînement', 'Назад к результатам тренировки',
      'Volver a los resultados de la práctica', '練習結果に戻る', 'Voltar aos resultados do treinamento',
      'Zurück zu den Trainingsergebnissen', 'Nazad na rezultate obuke', '훈련 결과로 돌아가기',
    ],
    backTraining: [
      '返回筛选', 'Back to screening', 'Retour au tri', 'Назад к отбору', 'Volver al cribado',
      'スクリーニングに戻る', 'Voltar à triagem', 'Zurück zum Screening', 'Nazad na skrining', '선별로 돌아가기',
    ],
    unavailable: [
      '请从已提交的训练结果进入复盘。', 'Open training review from your submitted results.',
      'Ouvrez la relecture depuis vos résultats remis.', 'Откройте разбор из результатов сданной тренировки.',
      'Abra la revisión desde los resultados de una práctica entregada.', '提出済みの練習結果から振り返りを開いてください。',
      'Abra a revisão pelos resultados do treinamento entregue.', 'Öffnen Sie die Nachbesprechung über Ihre abgegebenen Trainingsergebnisse.',
      'Otvorite pregled iz rezultata predate obuke.', '제출한 훈련 결과에서 복기를 여세요.',
    ],
    loadError: [
      '无法打开训练复盘，请稍后重试。', 'Unable to open the training review. Try again shortly.',
      'Impossible d’ouvrir la relecture. Réessayez dans un instant.', 'Не удалось открыть разбор тренировки. Повторите попытку позже.',
      'No se pudo abrir la revisión. Vuelva a intentarlo en breve.', '振り返りを開けませんでした。しばらくしてから再試行してください。',
      'Não foi possível abrir a revisão. Tente novamente em instantes.', 'Die Nachbesprechung konnte nicht geöffnet werden. Versuchen Sie es erneut.',
      'Pregled obuke nije mogao da se otvori. Pokušajte ponovo uskoro.', '훈련 복기를 열 수 없습니다. 잠시 후 다시 시도하세요.',
    ],
    false_exclude: [
      '误排除', 'Incorrect exclusion', 'Exclusion erronée', 'Ошибочное исключение', 'Exclusión incorrecta',
      '誤った除外', 'Exclusão incorreta', 'Fälschlicher Ausschluss', 'Pogrešno isključivanje', '잘못된 제외',
    ],
    false_include: [
      '误纳入', 'Incorrect inclusion', 'Inclusion erronée', 'Ошибочное включение', 'Inclusión incorrecta',
      '誤った採用', 'Inclusão incorreta', 'Fälschlicher Einschluss', 'Pogrešno uključivanje', '잘못된 포함',
    ],
    false_exclude_detail: [
      '误排除（可能漏筛）', 'Incorrect exclusion (potential missed record)', 'Exclusion erronée (référence potentiellement manquée)',
      'Ошибочное исключение (запись могла быть пропущена)', 'Exclusión incorrecta (posible referencia omitida)',
      '誤った除外（見落としの可能性）', 'Exclusão incorreta (possível registro perdido)',
      'Fälschlicher Ausschluss (möglicherweise übersehener Eintrag)', 'Pogrešno isključivanje (moguće propušten zapis)', '잘못된 제외(문헌 누락 가능성)',
    ],
    false_include_detail: [
      '误纳入（过松）', 'Incorrect inclusion (too permissive)', 'Inclusion erronée (critères trop permissifs)',
      'Ошибочное включение (слишком мягкий отбор)', 'Inclusión incorrecta (criterio demasiado flexible)',
      '誤った採用（基準が緩すぎる）', 'Inclusão incorreta (triagem permissiva demais)',
      'Fälschlicher Einschluss (zu großzügig)', 'Pogrešno uključivanje (preblag kriterijum)', '잘못된 포함(기준이 지나치게 관대함)',
    ],
    groups: [
      '复盘分组', 'Review groups', 'Groupes de relecture', 'Группы разбора', 'Grupos de revisión',
      '振り返りのグループ', 'Grupos da revisão', 'Gruppen der Nachbesprechung', 'Grupe za pregled', '복기 그룹',
    ],
    groupCount: [
      '{group}（{count}）', '{group} ({count})', '{group} ({count})', '{group} ({count})', '{group} ({count})',
      '{group}（{count}件）', '{group} ({count})', '{group} ({count})', '{group} ({count})', '{group} ({count}건)',
    ],
    patterns: [
      '偏差模式汇总', 'Screening pattern summary', 'Synthèse des écarts', 'Сводка типичных расхождений',
      'Resumen de patrones de discrepancia', '判断の偏りのまとめ', 'Resumo de padrões de divergência',
      'Übersicht über Abweichungsmuster', 'Sažetak obrazaca odstupanja', '판정 편차 패턴 요약',
    ],
    patternCount: [
      '查看 {count} 条{direction}', 'Read {count} · {direction}', 'Lire {count} · {direction}',
      'Открыть {count} · {direction}', 'Leer {count} · {direction}', '{direction} {count} 件を読む',
      'Ler {count} · {direction}', '{count} lesen · {direction}', 'Pročitaj {count} · {direction}', '{direction} {count}건 읽기',
    ],
    noPatterns: [
      '本次训练没有判定偏差。', 'This attempt has no discrepancies in decisions.',
      'Cette tentative ne présente aucun écart de décision.', 'В этой попытке нет расхождений в решениях.',
      'En este intento no hay discrepancias de decisión.', '今回の練習では判定の相違はありません。',
      'Não há divergências nas decisões desta tentativa.', 'Die Entscheidungen in diesem Versuch weichen nicht ab.',
      'U ovom pokušaju nema odstupanja u odlukama.', '이번 훈련에는 판정 차이가 없습니다.',
    ],
    flags: [
      '标记规范性提示', 'Decision-recording guidance', 'Conseils de saisie des décisions', 'Замечания к оформлению решений',
      'Orientación para registrar decisiones', '判定の記録に関するヒント', 'Orientações para registrar decisões',
      'Hinweise zur Dokumentation von Entscheidungen', 'Smernice za beleženje odluka', '판정 기록 안내',
    ],
    empty_reason: [
      '缺少排除理由。请在排除时写明对应标准。', 'Exclusion reason missing. Record which criterion justifies the decision.',
      'Motif d’exclusion absent. Indiquez le critère qui justifie la décision.', 'Не указана причина исключения. Запишите критерий, обосновывающий решение.',
      'Falta el motivo de exclusión. Indique el criterio que justifica la decisión.', '除外理由がありません。該当する基準を記録してください。',
      'Falta o motivo da exclusão. Informe o critério que justifica a decisão.', 'Der Ausschlussgrund fehlt. Halten Sie das maßgebliche Kriterium fest.',
      'Nedostaje razlog isključivanja. Zabeležite kriterijum koji opravdava odluku.', '제외 사유가 없습니다. 판정 근거가 된 기준을 기록하세요.',
    ],
    uncertain_reason: [
      '排除理由表达了不确定。无法判断时，可先暂时跳过。', 'The exclusion reason is uncertain. Skip the record for now if you cannot decide.',
      'Le motif d’exclusion exprime un doute. Passez la référence pour l’instant si vous ne pouvez pas trancher.',
      'Причина исключения выражает сомнение. Если решение пока невозможно, пропустите запись.',
      'El motivo de exclusión expresa incertidumbre. Si no puede decidir, omita el registro por ahora.',
      '除外理由が不確かです。判断できない場合は、いったんスキップできます。',
      'O motivo da exclusão expressa incerteza. Se não puder decidir, pule o registro por enquanto.',
      'Der Ausschlussgrund drückt Unsicherheit aus. Überspringen Sie den Eintrag zunächst, wenn Sie noch nicht entscheiden können.',
      'Razlog isključivanja izražava nesigurnost. Ako ne možete da odlučite, za sada preskočite zapis.',
      '제외 사유가 불확실합니다. 아직 판단하기 어렵다면 문헌을 임시로 건너뛰세요.',
    ],
    tier_pattern: [
      '重复偏差', 'Recurring discrepancy', 'Écart récurrent', 'Повторяющееся расхождение', 'Discrepancia recurrente',
      '繰り返しの相違', 'Divergência recorrente', 'Wiederkehrende Abweichung', 'Ponavljajuće odstupanje', '반복된 판정 차이',
    ],
    tier_isolated: [
      '个别偏差', 'Isolated discrepancy', 'Écart isolé', 'Единичное расхождение', 'Discrepancia aislada',
      '個別の相違', 'Divergência isolada', 'Einzelne Abweichung', 'Pojedinačno odstupanje', '개별 판정 차이',
    ],
    tier_flag: [
      '规范性提示', 'Recording guidance', 'Conseil de saisie', 'Замечание к записи', 'Orientación de registro',
      '記録のヒント', 'Orientação de registro', 'Dokumentationshinweis', 'Smernica za beleženje', '기록 안내',
    ],
    yourAnswer: [
      '本人判定与理由', 'Your decision and reason', 'Votre décision et son motif', 'Ваше решение и причина',
      'Tu decisión y su motivo', 'あなたの判定と理由', 'Sua decisão e motivo', 'Ihre Entscheidung und Begründung',
      'Vaša odluka i razlog', '내 판정과 사유',
    ],
    goldAnswer: [
      '金标准判定与理由', 'Reference decision and reason', 'Décision de référence et son motif', 'Эталонное решение и причина',
      'Decisión de referencia y su motivo', '基準の判定と理由', 'Decisão de referência e motivo',
      'Referenzentscheidung und Begründung', 'Referentna odluka i razlog', '기준 판정과 사유',
    ],
    abstract: [
      '查看摘要', 'Read abstract', 'Lire le résumé', 'Прочитать аннотацию', 'Leer el resumen',
      '抄録を読む', 'Ler resumo', 'Abstract lesen', 'Pročitaj sažetak', '초록 읽기',
    ],
    noDecision: [
      '未记录判定', 'No decision recorded', 'Aucune décision saisie', 'Решение не записано', 'No se registró ninguna decisión',
      '判定の記録なし', 'Nenhuma decisão registrada', 'Keine Entscheidung erfasst', 'Odluka nije zabeležena', '기록된 판정 없음',
    ],
    progressLabel: [
      '复盘阅读进度', 'Review reading progress', 'Progression de la relecture', 'Ход разбора', 'Progreso de lectura de la revisión',
      '振り返りの閲覧進捗', 'Progresso de leitura da revisão', 'Lesefortschritt der Nachbesprechung', 'Napredak čitanja pregleda', '복기 읽기 진행률',
    ],
    progress: [
      '已读 {seen} / {total} 条', '{seen} of {total} read', '{seen} sur {total} lus', 'Прочитано {seen} из {total}',
      '{seen} de {total} leídos', '{total} 件中 {seen} 件を閲覧済み', '{seen} de {total} lidos',
      '{seen} von {total} gelesen', 'Pročitano {seen} od {total}', '{total}건 중 {seen}건 읽음',
    ],
    pageNavigation: [
      '复盘翻页', 'Review pagination', 'Pagination de la relecture', 'Навигация по разбору', 'Paginación de la revisión',
      '振り返りのページ移動', 'Navegação da revisão', 'Navigation der Nachbesprechung', 'Kretanje kroz pregled', '복기 페이지 이동',
    ],
    position: [
      '第 {current} / {total} 条', 'Record {current} of {total}', 'Notice {current} sur {total}', 'Запись {current} из {total}',
      'Registro {current} de {total}', '{total} 件中 {current} 件目', 'Registro {current} de {total}',
      'Eintrag {current} von {total}', 'Zapis {current} od {total}', '{total}건 중 {current}번째',
    ],
    previous: [
      '上一条复盘', 'Previous review record', 'Notice précédente à relire', 'Предыдущая запись разбора', 'Registro anterior de revisión',
      '前の振り返り項目', 'Registro anterior da revisão', 'Vorheriger Eintrag der Nachbesprechung', 'Prethodni zapis pregleda', '이전 복기 항목',
    ],
    next: [
      '下一条复盘', 'Next review record', 'Notice suivante à relire', 'Следующая запись разбора', 'Siguiente registro de revisión',
      '次の振り返り項目', 'Registro seguinte da revisão', 'Nächster Eintrag der Nachbesprechung', 'Sledeći zapis pregleda', '다음 복기 항목',
    ],
    empty: [
      '本次训练没有需要复盘的条目。', 'There are no records to review in this attempt.',
      'Cette tentative ne contient aucune notice à relire.', 'В этой попытке нет записей для разбора.',
      'No hay registros para revisar en este intento.', '今回の練習で振り返る項目はありません。',
      'Não há registros para revisar nesta tentativa.', 'In diesem Versuch gibt es keine Einträge zur Nachbesprechung.',
      'U ovom pokušaju nema zapisa za pregled.', '이번 훈련에는 복기할 문헌이 없습니다.',
    ],
    export: [
      '导出复盘报告（DOCX）', 'Export review report (DOCX)', 'Exporter le rapport de relecture (DOCX)',
      'Экспортировать отчёт о разборе (DOCX)', 'Exportar informe de revisión (DOCX)', '振り返りレポートを出力（DOCX）',
      'Exportar relatório da revisão (DOCX)', 'Nachbesprechungsbericht exportieren (DOCX)',
      'Izvezi izveštaj o pregledu (DOCX)', '복기 보고서 내보내기(DOCX)',
    ],
    exporting: [
      '正在生成复盘报告…', 'Preparing the training review report…', 'Préparation du rapport de relecture…',
      'Подготовка отчёта о разборе…', 'Preparando el informe de revisión…', '振り返りレポートを作成中…',
      'Preparando o relatório da revisão…', 'Der Nachbesprechungsbericht wird erstellt…', 'Priprema izveštaja o pregledu…', '복기 보고서를 만드는 중…',
    ],
    exported: [
      '复盘报告已开始下载。', 'Training review report download started.', 'Téléchargement du rapport de relecture lancé.',
      'Началось скачивание отчёта о разборе.', 'Se ha iniciado la descarga del informe de revisión.', '振り返りレポートのダウンロードを開始しました。',
      'O download do relatório da revisão foi iniciado.', 'Der Download des Nachbesprechungsberichts wurde gestartet.',
      'Preuzimanje izveštaja o pregledu je počelo.', '복기 보고서 다운로드를 시작했습니다.',
    ],
    exportError: [
      '无法导出复盘报告，请重试。', 'Unable to export the training review report. Try again.',
      'Impossible d’exporter le rapport de relecture. Réessayez.', 'Не удалось экспортировать отчёт о разборе. Повторите попытку.',
      'No se pudo exportar el informe de revisión. Inténtelo de nuevo.', '振り返りレポートを出力できませんでした。再試行してください。',
      'Não foi possível exportar o relatório da revisão. Tente novamente.', 'Der Nachbesprechungsbericht konnte nicht exportiert werden. Versuchen Sie es erneut.',
      'Izvoz izveštaja o pregledu nije uspeo. Pokušajte ponovo.', '복기 보고서를 내보낼 수 없습니다. 다시 시도하세요.',
    ],
  };
  const entries = Object.entries(rows).map(([key, row]) =>
    Object.assign(row, { aliases: ['pilotReview.' + key] }));
  window.RFLang.register(entries);
})();

/* Import library labels in workspace locale order. */
(() => {
  'use strict';
  const rows = [
    ["sources","已导入来源","Imported sources","Sources importées","Импортированные источники","Fuentes importadas","取り込み済みの出典","Fontes importadas","Importierte Quellen","Увезени извори","가져온 출처"],
    ["add","添加文献","Add references","Ajouter des références","Добавить записи","Añadir referencias","文献を追加","Adicionar referências","Literatur hinzufügen","Додај референце","문헌 추가"],
    ["duplicates","疑似重复","Possible duplicates","Doublons possibles","Возможные дубликаты","Posibles duplicados","重複候補","Possíveis duplicatas","Mögliche Dubletten","Могући дупликати","중복 후보"],
    ["pending","待核验","Pending review","À vérifier","На проверке","Pendientes de revisión","確認待ち","A verificar","Zu prüfen","За проверу","검토 대기"],
    ["confirmed","已确认重复","Confirmed duplicates","Doublons confirmés","Дубликаты подтверждены","Duplicados confirmados","重複を確認済み","Duplicatas confirmadas","Bestätigte Dubletten","Потврђени дупликати","중복 확인됨"],
    ["distinct","已确认不同","Confirmed distinct","Références distinctes","Разные записи","Referencias distintas","別文献と確認済み","Referências distintas","Verschiedene Einträge","Различите референце","서로 다른 문헌"],
    ["review","核验疑似重复","Review possible duplicates","Vérifier les doublons possibles","Проверить возможные дубликаты","Revisar posibles duplicados","重複候補を確認","Revisar possíveis duplicatas","Mögliche Dubletten prüfen","Провери могуће дупликате","중복 후보 검토"],
    ["batch","批次核验","Review import batches","Vérifier les lots d’importation","Проверить партии импорта","Revisar lotes de importación","取り込みバッチを確認","Revisar lotes de importação","Importvorgänge prüfen","Провери увезене серије","가져오기 배치 검토"],
    ["batch_count","批次核验 · {0} 组待处理","Import review · {0} groups pending","Vérifier les imports · {0} groupes à traiter","Проверка импорта · групп в ожидании: {0}","Revisar importación · {0} grupos pendientes","取り込み確認 · {0} グループ待ち","Revisar importação · {0} grupos pendentes","Importprüfung · {0} ausstehende Gruppen","Провера увоза · {0} група на чекању","가져오기 검토 · 대기 중 {0}그룹"],
    ["row_count","当前识别记录 · {0} 条","Current identified records · {0}","Références identifiées en cours · {0}","Учтённые записи · {0}","Registros identificados actuales · {0}","現在の識別済みレコード · {0} 件","Registros identificados atuais · {0}","Erfasste Datensätze · {0}","Тренутни идентификовани записи · {0}","현재 식별된 레코드 · {0}개"],
    ["withdraw","撤回来源 {0}","Withdraw source {0}","Retirer la source {0}","Отозвать источник {0}","Retirar la fuente {0}","出典 {0} を取り下げる","Retirar a fonte {0}","Quelle {0} zurückziehen","Повуци извор {0}","출처 {0} 철회"],
    ["manage","管理条目","Manage entries","Gérer les notices","Управление записями","Gestionar registros","文献項目を管理","Gerenciar registros","Einträge verwalten","Управљај записима","항목 관리"],
    ["more_sources","加载更多来源","Load more sources","Charger plus de sources","Показать ещё источники","Cargar más fuentes","出典をさらに読み込む","Carregar mais fontes","Weitere Quellen laden","Учитај још извора","출처 더 보기"],
    ["more_rows","加载更多记录","Load more records","Charger plus de références","Показать ещё записи","Cargar más registros","レコードをさらに読み込む","Carregar mais registros","Weitere Datensätze laden","Учитај још записа","레코드 더 보기"],
    ["empty","暂无导入来源","No imported sources","Aucune source importée","Нет импортированных источников","Sin fuentes importadas","取り込み済みの出典がありません","Nenhuma fonte importada","Keine importierten Quellen","Нема увезених извора","가져온 출처 없음"],
    ["empty_file","此来源暂无记录","This source has no records","Cette source ne contient aucune référence","В источнике нет записей","Esta fuente no tiene registros","この出典にレコードがありません","Esta fonte não tem registros","Diese Quelle enthält keine Datensätze","Овај извор нема записа","이 출처에 레코드 없음"],
    ["legacy","此旧来源可从批次查看。","Open the batch to review this legacy source.","Ouvrez le lot pour consulter cette ancienne source.","Откройте партию для просмотра старого источника.","Abra el lote para consultar esta fuente heredada.","この旧形式の出典はバッチから確認できます。","Abra o lote para consultar esta fonte antiga.","Öffnen Sie den Importvorgang für diese ältere Quelle.","Отвори серију да прегледаш стари извор.","이 이전 출처는 배치에서 확인하세요."]
  ];
  // These labels describe this import workspace; preserve existing global terms.
  const localOnly = new Set(['duplicates', 'pending', 'confirmed', 'review', 'batch']);
  RFLang.register(rows.map(([key,...labels]) => Object.assign(labels,{aliases:['import.library.'+key], aliasOnly:localOnly.has(key)})));
})();

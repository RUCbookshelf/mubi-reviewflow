/* Analysis display vocabulary. Machine enum values and source text are not rewritten. */
(function () {
  'use strict';
  const pairs = [
    ["合并斜率","Pooled slope","Pente combinée","Сводный наклон","Pendiente combinada","統合傾き","Inclinação combinada","Gepoolte Steigung","Обједињени нагиб","통합 기울기"],
    ["缺失或有冲突的研究","Studies with missing or conflicting data","Études avec données manquantes ou contradictoires","Исследования с пропусками или расхождениями","Estudios con datos faltantes o contradictorios","データ欠損または不一致のある研究","Estudos com dados ausentes ou conflitantes","Studien mit fehlenden oder widersprüchlichen Daten","Студије са недостајућим или опречним подацима","자료가 누락되거나 일치하지 않는 연구"],
    ["未计入的研究","Studies omitted","Études non prises en compte","Неучтённые исследования","Estudios omitidos","集計対象外の研究","Estudos omitidos","Nicht berücksichtigte Studien","Неукључене студије","포함되지 않은 연구"],
    ["中位数","Median","Médiane","Медиана","Mediana","中央値","Mediana","Median","Медијана","중앙값"],
    ["均值","Mean","Moyenne","Среднее","Media","平均値","Média","Mittelwert","Средња вредност","평균"],
    ["上次命中数为 0 或未记录","Previous hits: 0 or not recorded","Résultats précédents : 0 ou non renseignés","Предыдущий поиск: 0 или нет данных","Resultados anteriores: 0 o sin registrar","前回のヒット数は 0 件または未記録","Resultados anteriores: 0 ou não registrados","Letzte Trefferzahl: 0 oder nicht erfasst","Претходни број резултата је 0 или није забележен","이전 검색 결과 0건 또는 미기록"],
    ["尚未评估","Not assessed","Non évalué","Нет оценки","Sin evaluar","未評価","Não avaliado","Nicht bewertet","Није оцењено","미평가"],
    ["预览（未保存）","Preview (unsaved)","Aperçu (non enregistré)","Предпросмотр (не сохранено)","Vista previa (sin guardar)","プレビュー（未保存）","Prévia (não salva)","Vorschau (nicht gespeichert)","Преглед (није сачувано)","미리 보기(저장 안 됨)"],
    ["剔除的研究","Omitted study","Étude omise","Исключённое исследование","Estudio omitido","除外した研究","Estudo omitido","Ausgelassene Studie","Изостављена студија","제외한 연구"],
    ["截至年份","Through year","Jusqu’en","По год включительно","Hasta el año","集計最終年","Até o ano","Bis einschließlich","До године","해당 연도까지"],
    ["效应量估计值","Effect estimate","Estimation de l’effet","Оценка эффекта","Estimación del efecto","効果推定値","Estimativa do efeito","Effektschätzer","Процена ефекта","효과 추정치"],
    ["Egger 截距","Egger intercept","Ordonnée à l’origine d’Egger","Свободный член регрессии Эггера","Intercepto de Egger","Egger 検定の切片","Intercepto de Egger","Egger-Achsenabschnitt","Одсечак Егерове регресије","Egger 절편"],
    ["请选择以四位数记录年份的研究特征。","Select a study characteristic with four-digit years.","Choisissez une caractéristique indiquant l’année sur quatre chiffres.","Выберите характеристику с четырёхзначным годом.","Seleccione una característica con años de cuatro cifras.","年を4桁で記録した研究特性を選択してください。","Selecione uma característica com anos de quatro dígitos.","Wählen Sie ein Merkmal mit vierstelligen Jahreszahlen.","Изаберите карактеристику са четвороцифреном годином.","연도가 네 자리로 기록된 연구 특성을 선택하세요."],
    ["查看 JSON 格式示例","View JSON format example","Voir un exemple JSON","Пример формата JSON","Ver ejemplo del formato JSON","JSON 形式の例を表示","Ver exemplo do formato JSON","JSON-Formatbeispiel anzeigen","Прикажи пример формата JSON","JSON 형식 예시 보기"],
    ["单选和多选维度至少需要两个选项，用逗号分隔。填空维度无需填写选项。","Enter at least two comma-separated options for single or multiple choice. Text fields need no options.","Indiquez au moins deux options séparées par des virgules pour les choix simples ou multiples. Un champ libre ne requiert aucune option.","Для одиночного или множественного выбора укажите не менее двух вариантов через запятую. Для текстового поля варианты не нужны.","Para la selección única o múltiple, introduzca al menos dos opciones separadas por comas. Los campos de texto no requieren opciones.","単一選択と複数選択では、2 つ以上の選択肢をコンマで区切って入力します。自由記述では不要です。","Para escolha única ou múltipla, insira pelo menos duas opções separadas por vírgulas. Campos de texto dispensam opções.","Bei Einfach- oder Mehrfachauswahl mindestens zwei Optionen durch Kommas trennen. Textfelder benötigen keine Optionen.","За један или више одговора унесите најмање две опције раздвојене зарезом. Текстуална поља не захтевају опције.","단일·복수 선택 항목은 두 가지 이상을 쉼표로 구분해 입력합니다. 주관식에는 선택지가 필요하지 않습니다."],
    ["比较排除前后的合并结果","Compare pooled results before and after exclusion","Comparer les résultats combinés avant et après exclusion","Сравнить объединённые результаты до и после исключения","Comparar los resultados combinados antes y después de la exclusión","除外前後の統合結果を比較","Comparar os resultados combinados antes e após a exclusão","Gepoolte Ergebnisse vor und nach Ausschluss vergleichen","Упореди обједињене резултате пре и после искључења","제외 전후의 통합 결과 비교"],
    ["Per arm: n, median and minimum/maximum or Q1/Q3; explicit method; source table/page and units","Per arm: n, median and minimum/maximum or Q1/Q3; explicit method; source table/page and units","Pour chaque bras, indiquer n, la médiane et les valeurs minimales et maximales ou Q1/Q3. Préciser la méthode, le tableau ou la page source et les unités.","Для каждой группы укажите n, медиану и минимум/максимум или Q1/Q3. Явно выберите метод, укажите таблицу или страницу источника и единицы измерения.","Por brazo, n, mediana y mínimo/máximo o Q1/Q3. Especifique el método, la tabla o página de origen y las unidades.","各群の n、中央値、最小値と最大値または Q1/Q3。推定方法を明示し、出典の表番号・ページと単位を記録","Por braço, n, mediana e mínimo/máximo ou Q1/Q3. Especifique o método, a tabela ou página de origem e as unidades.","Je Studienarm n, Median und Minimum/Maximum oder Q1/Q3 angeben. Methode, Tabelle oder Seite der Quelle und Einheiten ausdrücklich nennen.","За сваку групу наведите n, медијану и минимум/максимум или Q1/Q3. Изричито изаберите метод и наведите табелу или страницу извора и јединице мере.","각 군의 n, 중앙값, 최솟값과 최댓값 또는 Q1/Q3. 추정 방법을 명시하고 출처의 표 번호와 페이지, 단위를 기록"],
    ["MD / SMD (estimated summaries)","MD / SMD (estimated summaries)","MD / SMD (statistiques résumées estimées)","MD / SMD (расчётные сводные показатели)","MD / SMD (estadísticos de resumen estimados)","MD / SMD（推定した要約統計量）","MD / SMD (estatísticas de resumo estimadas)","MD / SMD (geschätzte zusammenfassende Statistiken)","MD / SMD (процењени збирни показатељи)","MD / SMD(추정한 요약 통계량)"],
    ["零格需显式选择连续性校正或改走 zero_cell_binary 路径","For zero cells, explicitly choose a continuity correction or use zero_cell_binary.","En présence de cellules nulles, choisir explicitement une correction de continuité ou utiliser la procédure zero_cell_binary.","Если есть нулевые ячейки, явно выберите поправку на непрерывность или используйте способ ввода zero_cell_binary.","Si hay celdas con cero, seleccione explícitamente una corrección de continuidad o use la vía zero_cell_binary.","度数が 0 のセルがある場合は、連続性補正を明示的に選択するか、zero_cell_binary を使用してください。","Se houver células com zero, selecione explicitamente uma correção de continuidade ou use a via zero_cell_binary.","Bei Nullzellen ausdrücklich eine Kontinuitätskorrektur auswählen oder das Verfahren zero_cell_binary verwenden.","Ако има ћелија са нулом, изричито изаберите корекцију за континуитет или користите начин уноса zero_cell_binary.","빈도가 0인 셀이 있으면 연속성 보정을 명시적으로 선택하거나 zero_cell_binary를 사용하세요."],
    ["RR/OR 的 SE 在对数尺度上合成","For RR/OR, pooling uses the SE on the log scale.","Les SE des RR/OR sont combinées sur l’échelle logarithmique.","При объединении RR/OR используются значения SE на логарифмической шкале.","Para RR/OR, la síntesis utiliza el SE en la escala logarítmica.","RR/OR の統合には対数尺度の SE を用います。","Para RR/OR, a síntese usa o SE na escala logarítmica.","Die SE für RR/OR werden auf der logarithmischen Skala zusammengefasst.","При обједињавању RR/OR користе се вредности SE на логаритамској скали.","RR/OR을 통합할 때는 로그 척도의 SE를 사용합니다."],
    ["RD 的区间方法与本库逆方差主路径不同，录入前核对一致口径","The RD interval method differs from the main inverse-variance method in this library. Check that the methods are consistent before entry.","Pour la RD, la méthode de calcul de l’intervalle diffère de celle de la procédure principale de pondération par l’inverse de la variance de cette bibliothèque. Vérifier la compatibilité des méthodes avant la saisie.","Метод расчёта интервала для RD отличается от основного метода этой библиотеки со взвешиванием по обратной дисперсии. Перед вводом проверьте сопоставимость методов.","El método para calcular el intervalo de RD difiere del método principal de esta biblioteca, que usa la varianza inversa. Compruebe la compatibilidad antes de introducir los datos.","RD の区間推定法は、このライブラリの標準的な逆分散法で用いる方法と異なります。入力前に推定方法の整合性を確認してください。","O método de cálculo do intervalo de RD difere do método principal desta biblioteca, que usa a variância inversa. Verifique a compatibilidade antes de inserir os dados.","Bei der RD unterscheidet sich die Intervallmethode vom Standardverfahren dieser Bibliothek mit inverser Varianzgewichtung. Vor der Eingabe die Vereinbarkeit der Methoden prüfen.","Метод израчунавања интервала за RD разликује се од главног метода ове библиотеке са пондерисањем инверзном варијансом. Пре уноса проверите упоредивост метода.","RD의 구간 추정 방법은 이 라이브러리의 기본 역분산법에서 사용하는 방법과 다릅니다. 입력 전에 추정 방법이 일치하는지 확인하세요."],
    ["与 arm_events_totals 等价：4 个计数即两臂事件/人数","Equivalent to arm_events_totals. The 4 counts are the number of events and the total number of participants in each arm.","Équivalent à arm_events_totals. Les 4 effectifs correspondent au nombre d’événements et au nombre de participants dans chacun des deux bras.","Эквивалентно arm_events_totals. Требуются 4 числа — количество событий и участников в каждой из двух групп.","Equivale a arm_events_totals. Los 4 recuentos corresponden al número de eventos y al total de participantes de cada brazo.","arm_events_totals と同等です。4 つの値は、両群それぞれのイベント数と参加者数です。","Equivale a arm_events_totals. As 4 contagens correspondem ao número de eventos e ao total de participantes de cada braço.","Entspricht arm_events_totals. Die 4 Zahlen geben für beide Studienarme jeweils die Anzahl der Ereignisse und der Teilnehmenden an.","Еквивалентно је уносу arm_events_totals. Потребна су 4 броја — број догађаја и број учесника у свакој од две групе.","arm_events_totals와 동일합니다. 4개 값은 두 군 각각의 사건 수와 참여자 수입니다."],
    ["把计数转换为相关系数仅用于与相关型结局合并，不能当作效应量合成的替代","Convert counts to correlations only for pooling with correlation-based outcomes. This conversion cannot replace effect size synthesis.","Convertir les effectifs en coefficients de corrélation uniquement pour les combiner avec des résultats exprimés en corrélations. Cette conversion ne remplace pas la synthèse des tailles d’effet.","Преобразуйте частоты в коэффициент корреляции только для объединения с исходами, выраженными через корреляцию. Такое преобразование не заменяет обобщение величин эффекта.","Convierta los recuentos en coeficientes de correlación solo para combinarlos con desenlaces expresados como correlaciones. Esta conversión no sustituye a la síntesis de tamaños del efecto.","度数から相関係数への変換は、相関で表すアウトカムと統合する場合に限ります。効果量の統合の代わりにはなりません。","Converta as contagens em coeficientes de correlação apenas para combiná-las com desfechos expressos como correlações. Essa conversão não substitui a síntese de tamanhos de efeito.","Häufigkeiten nur zur gemeinsamen Auswertung mit korrelationsbasierten Ergebnissen in Korrelationskoeffizienten umrechnen. Die Umrechnung ersetzt keine Synthese von Effektgrößen.","Претварајте учесталости у коефицијент корелације само ради обједињавања са исходима израженим корелацијом. То претварање не може заменити обједињавање величина ефекта.","빈도를 상관계수로 변환하는 방법은 상관계수로 표시한 결과와 통합할 때만 사용합니다. 이 변환으로 효과크기 통합을 대신할 수 없습니다."],
    ["使用不一致对 (b, c)；某侧零不一致对时必须显式选择校正","Use discordant pairs (b, c). If either discordant count is zero, explicitly choose a correction.","Utiliser les paires discordantes (b, c). Si b ou c est nul, choisir explicitement une correction.","Используются числа несогласованных пар (b, c). Если одно из них равно нулю, необходимо явно выбрать поправку.","Use los pares discordantes (b, c). Si en uno de los dos sentidos no hay pares discordantes, debe seleccionar explícitamente una corrección.","不一致ペアの数 (b, c) を用います。いずれか一方が 0 の場合は、補正方法を明示的に選択してください。","Use os pares discordantes (b, c). Se não houver pares discordantes em um dos dois sentidos, selecione explicitamente uma correção.","Die diskordanten Paare (b, c) verwenden. Ist b oder c gleich null, muss ausdrücklich eine Korrektur gewählt werden.","Користе се бројеви несагласних парова (b, c). Ако је један од њих једнак нули, морате изричито изабрати корекцију.","불일치 쌍의 수 (b, c)를 사용합니다. 어느 한쪽의 불일치 쌍이 0이면 보정 방법을 명시적으로 선택해야 합니다."],
    ["配对效应量与独立两臂效应量属于不同族，禁止混池","Paired effects and independent two-arm effects belong to different families and must be pooled separately.","Les tailles d’effet pour données appariées et celles pour deux bras indépendants appartiennent à des familles différentes. Il est interdit de les combiner.","Величины эффекта для парных данных и для двух независимых групп относятся к разным семействам. Объединять их нельзя.","Los efectos de datos pareados y los de dos brazos independientes pertenecen a familias distintas y no se pueden combinar.","対応のあるデータの効果量と独立した 2 群の効果量は種類が異なるため、一緒に統合できません。","Os efeitos de dados pareados e os de dois braços independentes pertencem a famílias distintas e não podem ser combinados.","Effektgrößen für gepaarte Daten und für zwei unabhängige Studienarme gehören verschiedenen Familien an und dürfen nicht gemeinsam gepoolt werden.","Величине ефекта за упарене податке и за две независне групе припадају различитим породицама. Не смеју се обједињавати.","대응 자료의 효과크기와 독립된 두 군의 효과크기는 유형이 달라 함께 통합할 수 없습니다."],
    ["MD 要求两臂同一测量工具；跨工具差异考虑 SMD","MD requires the same measurement instrument in both arms. Consider SMD when instruments differ.","La MD exige le même instrument de mesure dans les deux bras. En cas d’instruments différents, envisager la SMD.","Для MD в обеих группах нужен один и тот же измерительный инструмент. Если инструменты различаются, рассмотрите SMD.","La MD exige el mismo instrumento de medición en ambos brazos. Si los instrumentos difieren, considere la SMD.","MD には両群で同じ測定用具を使用している必要があります。異なる測定用具での差を扱う場合は SMD を検討してください。","A MD exige o mesmo instrumento de medida nos dois braços. Se os instrumentos forem diferentes, considere a SMD.","Die MD setzt dasselbe Messinstrument in beiden Studienarmen voraus. Bei unterschiedlichen Instrumenten die SMD in Betracht ziehen.","За MD је потребан исти мерни инструмент у обе групе. Ако се инструменти разликују, размотрите SMD.","MD를 사용하려면 두 군의 측정 도구가 같아야 합니다. 서로 다른 도구로 측정한 차이를 다룰 때는 SMD를 고려하세요."],
    ["SMD 采用 Hedges g（含小样本校正）","SMD uses Hedges g with a small-sample correction.","La SMD est calculée avec Hedges g, correction pour petits échantillons comprise.","Для SMD используется Hedges g с поправкой на малый размер выборки.","La SMD se calcula con Hedges g e incluye la corrección para muestras pequeñas.","SMD には小標本補正を含む Hedges g を使用します。","A SMD é calculada com Hedges g e inclui a correção para amostras pequenas.","Die SMD wird mit Hedges g einschließlich der Korrektur für kleine Stichproben berechnet.","За SMD се користи Hedges g са корекцијом за мали узорак.","SMD에는 소표본 보정을 포함한 Hedges g를 사용합니다."],
    ["均值的对数比适合正偏态或比率型结局；当前为录入格式，合成接线由注册表标注","The log ratio of means suits positively skewed or ratio-scale outcomes. This entry format is available now. The registry indicates whether pooling is supported.","Le logarithme du rapport des moyennes convient aux résultats asymétriques à droite ou mesurés sur une échelle de rapport. Il s’agit ici d’un format de saisie. Le registre indique si la synthèse est prise en charge.","Логарифм отношения средних подходит для исходов с правосторонней асимметрией или измеренных по шкале отношений. Здесь это формат ввода. Возможность объединения указана в реестре.","El logaritmo de la razón de medias es adecuado para desenlaces con asimetría positiva o en escala de razón. Por ahora es un formato de entrada. El registro indica si está conectado a la síntesis.","平均値の比の対数は、右に歪んだアウトカムや比で表すアウトカムに適しています。現時点では入力形式として提供しており、統合処理への対応状況はレジストリに記載されています。","O logaritmo da razão de médias é adequado para desfechos com assimetria positiva ou em escala de razão. Por enquanto, é um formato de entrada. O registro indica se está integrado à síntese.","Der logarithmierte Quotient der Mittelwerte eignet sich für rechtsschiefe oder verhältnisskalierte Ergebnisse. Hier handelt es sich um ein Eingabeformat. Das Register gibt an, ob die Synthese unterstützt wird.","Логаритам односа средина погодан је за исходе са позитивном асиметријом или исходе мерене на скали односа. Овде је то формат уноса. Могућност обједињавања наведена је у регистру.","평균비의 로그는 오른쪽으로 치우친 결과나 비율로 나타내는 결과에 적합합니다. 현재 입력 형식으로 제공되며 통합 분석 연계 여부는 레지스트리에 표시됩니다."],
    ["用对照组 SD 标准化，适合两臂 SD 差异悬殊（如天花板/地板效应）","Standardize using the control-arm SD when the two arms have very different SDs, for example because of ceiling or floor effects.","La standardisation utilise la SD du groupe témoin. Elle convient lorsque les SD des deux bras diffèrent fortement, par exemple en cas d’effet plafond ou plancher.","Для стандартизации используется SD контрольной группы. Метод подходит при больших различиях SD между группами, например при эффекте потолка или пола.","La estandarización usa la SD del grupo de control y es adecuada cuando las SD de los dos brazos difieren mucho, por ejemplo, por efectos de techo o suelo.","対照群の SD で標準化します。天井効果や床効果などで 2 群の SD が大きく異なる場合に適しています。","A padronização usa o SD do grupo controle e é adequada quando os valores de SD dos dois braços diferem muito, por exemplo, por efeitos de teto ou piso.","Die Standardisierung erfolgt mit der SD der Kontrollgruppe. Sie eignet sich bei stark unterschiedlichen SD der beiden Studienarme, etwa bei Decken- oder Bodeneffekten.","За стандардизацију се користи SD контролне групе. Метод је погодан када се вредности SD знатно разликују између група, на пример због ефекта плафона или пода.","대조군의 SD로 표준화합니다. 천장 효과나 바닥 효과 등으로 두 군의 SD가 크게 다를 때 적합합니다."],
    ["相关系数来源必须显式登记（correlation_source + note）","Explicitly record the source of the correlation (correlation_source + note).","Indiquer explicitement la source du coefficient de corrélation (correlation_source + note).","Необходимо явно указать источник коэффициента корреляции (correlation_source + note).","Debe registrar explícitamente la fuente del coeficiente de correlación (correlation_source + note).","相関係数の出典を必ず明記してください（correlation_source + note）。","Registre explicitamente a fonte do coeficiente de correlação (correlation_source + note).","Die Quelle des Korrelationskoeffizienten ausdrücklich dokumentieren (correlation_source + note).","Морате изричито навести извор коефицијента корелације (correlation_source + note).","상관계수의 출처를 반드시 명시하세요(correlation_source + note)."],
    ["配对 MD 与独立两臂 MD 混合需要协方差/多臂模块，不能直接混池","Combining paired MD and independent two-arm MD requires the covariance or multi-arm module. Do not pool them directly.","Pour combiner une MD appariée avec une MD issue de deux bras indépendants, utiliser le module de covariance ou d’études à plusieurs bras. Une combinaison directe est exclue.","Для объединения MD по парным данным и MD по двум независимым группам нужен модуль учёта ковариации или анализа нескольких групп. Напрямую объединять эти оценки нельзя.","Para combinar una MD de datos pareados con una MD de dos brazos independientes se necesita el módulo de covarianzas o de múltiples brazos. No se pueden combinar directamente.","対応のあるデータの MD と独立した 2 群の MD を統合するには、共分散・多群解析モジュールが必要です。直接統合することはできません。","Para combinar uma MD de dados pareados com uma MD de dois braços independentes, é necessário o módulo de covariâncias ou de múltiplos braços. Não é possível combiná-las diretamente.","Für die Kombination einer gepaarten MD mit einer MD aus zwei unabhängigen Studienarmen ist das Kovarianz- oder Mehrarmmodul erforderlich. Direktes gemeinsames Pooling ist unzulässig.","За обједињавање MD за упарене податке и MD за две независне групе потребан је модул за коваријансу или анализу више група. Ове процене се не смеју директно обједињавати.","대응 자료의 MD와 독립된 두 군의 MD를 통합하려면 공분산·다군 분석 모듈이 필요합니다. 두 값을 직접 통합할 수 없습니다."],
    ["按具体 format_name 而定（n、两时点/两处理均值、SD 或相关系数及来源）","Depends on format_name (n, means at two time points or under two treatments, SDs or a correlation and its source).","Selon format_name, indiquer n, les moyennes à deux temps ou sous deux traitements, les SD ou les coefficients de corrélation et leur source.","Зависит от format_name (n, средние для двух моментов измерения или двух вмешательств, SD либо коэффициент корреляции и его источник).","Depende de format_name (n, medias de dos momentos o tratamientos, SD o coeficiente de correlación y su fuente).","具体的な format_name によって異なります（n、2 時点または 2 つの処置の平均値、SD または相関係数とその出典）。","Depende de format_name (n, médias de dois momentos ou tratamentos, SD ou coeficiente de correlação e sua fonte).","Je nach format_name sind n, die Mittelwerte zu zwei Zeitpunkten oder unter zwei Behandlungen, die SD oder die Korrelationskoeffizienten und deren Quelle anzugeben.","Зависи од поља format_name (n, средине за две временске тачке или два третмана, SD или коефицијент корелације и његов извор).","구체적인 format_name에 따라 다릅니다(n, 두 시점 또는 두 처치의 평균, SD 또는 상관계수와 그 출처)."],
    ["不调整期效应/残留效应；design_note 必须记录序列信息","No adjustment is made for period or carryover effects. Record the treatment sequence in design_note.","Aucun ajustement pour les effets de période ou les effets résiduels. Décrire impérativement la séquence dans design_note.","Поправки на эффект периода и остаточный эффект не вносятся. Укажите последовательность вмешательств в поле design_note.","No se ajustan los efectos de período ni los efectos residuales. Registre la secuencia en design_note.","時期効果と持ち越し効果は調整しません。処置の順序を必ず design_note に記録してください。","Não há ajuste para efeitos de período nem para efeitos residuais. Registre a sequência em design_note.","Keine Adjustierung für Perioden- oder Übertragungseffekte. Die Behandlungsreihenfolge muss in design_note dokumentiert werden.","Не примењује се корекција за ефекат периода ни за заостали ефекат. У пољу design_note наведите редослед третмана.","시기 효과와 이월 효과를 보정하지 않습니다. design_note에 처치 순서를 반드시 기록하세요."],
    ["单组均值没有自然零假设，敏感性视图的方向标记对该 measure 关闭","A single-group mean has no natural null hypothesis. Direction markers are disabled for this measure in the sensitivity view.","La moyenne d’un groupe unique n’a pas d’hypothèse nulle naturelle. Pour cette valeur de measure, l’indicateur de direction est désactivé dans la vue de sensibilité.","Для среднего одной группы нет естественной нулевой гипотезы. Для этого значения measure в представлении анализа чувствительности отключены метки направления.","La media de un solo grupo no tiene una hipótesis nula natural. En la vista de sensibilidad se desactivan los indicadores de dirección para esta medida (measure).","単群の平均値には自明な帰無仮説がないため、この効果指標（measure）では感度分析画面の方向表示を無効にしています。","A média de um único grupo não tem uma hipótese nula natural. Na visualização de sensibilidade, os indicadores de direção ficam desativados para essa medida (measure).","Für den Mittelwert einer einzelnen Gruppe gibt es keine natürliche Nullhypothese. Für diesen Wert von measure ist die Richtungsanzeige in der Sensitivitätsansicht deaktiviert.","За средину једне групе нема природне нулте хипотезе. За ову вредност поља measure у приказу анализе осетљивости искључене су ознаке смера.","단일군 평균에는 자연스럽게 정해지는 귀무가설이 없으므로 이 효과 지표(measure)는 민감도 분석 화면에서 방향을 표시하지 않습니다."],
    ["事件数为 0 或等于总数（边界比例）时该格式不支持：模块不做连续性校正，需在原报告中核对事件计数或改用其他录入格式","This format excludes boundary proportions where the event count is 0 or equals the total. The module applies no continuity correction. Check the event count in the original report or choose another entry format.","Ce format ne prend pas en charge les proportions aux bornes, lorsque le nombre d’événements est égal à 0 ou à l’effectif total. Le module n’applique aucune correction de continuité. Vérifier le nombre d’événements dans le rapport original ou choisir un autre format de saisie.","Формат не поддерживает граничные доли, когда число событий равно 0 или общему числу участников. Модуль не применяет поправку на непрерывность. Сверьте число событий с исходным отчётом или выберите другой формат ввода.","Este formato no admite proporciones en los límites, cuando el número de eventos es 0 o igual al total. El módulo no aplica una corrección de continuidad. Verifique el número de eventos en el informe original o use otro formato de entrada.","イベント数が 0 または総数と等しい場合（割合が境界値の場合）、この形式は使用できません。このモジュールは連続性補正を行わないため、原報でイベント数を確認するか、別の入力形式を選択してください。","Este formato não aceita proporções nos limites, quando o número de eventos é 0 ou igual ao total. O módulo não aplica correção de continuidade. Confira o número de eventos no relatório original ou use outro formato de entrada.","Dieses Format unterstützt keine Anteilswerte an den Grenzen, bei denen die Ereigniszahl 0 oder gleich der Gesamtzahl ist. Das Modul führt keine Kontinuitätskorrektur durch. Die Ereigniszahlen im Originalbericht prüfen oder ein anderes Eingabeformat wählen.","Формат не подржава граничне пропорције када је број догађаја једнак 0 или укупном броју учесника. Модул не примењује корекцију за континуитет. Проверите број догађаја у изворном извештају или изаберите други формат уноса.","사건 수가 0이거나 전체 수와 같은 경우(비율이 경곗값인 경우)에는 이 형식을 사용할 수 없습니다. 이 모듈에서는 연속성 보정을 하지 않으므로 원문에서 사건 수를 확인하거나 다른 입력 형식을 선택하세요."],
    ["结果以 logit 尺度合成","Results are pooled on the logit scale.","Les résultats sont combinés sur l’échelle logit.","Результаты объединяются на шкале logit.","Los resultados se combinan en la escala logit.","結果は logit 尺度で統合します。","Os resultados são combinados na escala logit.","Die Ergebnisse werden auf der logit-Skala zusammengefasst.","Резултати се обједињавају на скали logit.","결과는 logit 척도에서 통합합니다."],
    ["假设 Poisson 计数独立、人时已知且无零事件","Assumes independent Poisson counts, known person-time and no zero-event counts.","On suppose que les nombres d’événements suivent des lois de Poisson indépendantes, que le temps-personne est connu et qu’aucun décompte n’est nul.","Предполагается, что числа событий независимы и имеют распределение Poisson, суммарное время наблюдения за всеми участниками известно и нет групп с нулём событий.","Se suponen recuentos de Poisson independientes, un tiempo-persona conocido y un número de eventos distinto de cero.","Poisson 分布に従う計数が独立で、観察人時間が既知であり、イベント数が 0 の群がないと仮定します。","Pressupõem-se contagens de Poisson independentes, tempo-pessoa conhecido e número de eventos diferente de zero.","Vorausgesetzt werden unabhängige Poisson-Zählungen, bekannte Personenzeiten und durchweg positive Ereigniszahlen.","Претпоставља се да су бројеви догађаја независни и да прате расподелу Poisson, да је познато укупно време праћења свих учесника и да нема група без догађаја.","Poisson 분포를 따르는 사건 수가 서로 독립이고 총 관찰 인시간이 알려져 있으며 사건 수가 0인 군이 없다고 가정합니다."],
    ["precision_scale 必须显式声明 SE/CI 所在尺度，避免双重变换","Explicitly specify the SE/CI scale in precision_scale to avoid transforming it twice.","Indiquer explicitement dans precision_scale l’échelle des SE/CI afin d’éviter une double transformation.","Явно укажите в поле precision_scale шкалу SE/CI, чтобы избежать повторного преобразования.","Indique explícitamente en precision_scale la escala del SE/CI para evitar una doble transformación.","二重変換を防ぐため、precision_scale で SE/CI の尺度を必ず明示してください。","Indique explicitamente em precision_scale a escala do SE/CI para evitar uma transformação dupla.","Die Skala von SE/CI in precision_scale ausdrücklich angeben, um eine doppelte Transformation zu vermeiden.","У пољу precision_scale изричито наведите скалу за SE/CI да бисте избегли двоструку трансформацију.","이중 변환을 방지하려면 precision_scale에 SE/CI의 척도를 반드시 명시하세요."],
    ["SE 或 CI（按格式）","SE or CI, depending on the format","SE ou CI selon le format","SE или CI (в зависимости от формата)","SE o CI, según el formato","SE または CI（形式による）","SE ou CI, conforme o formato","Je nach Format SE oder CI","SE или CI (у зависности од формата)","SE 또는 CI(형식에 따라 다름)"],
    ["由检验统计量反推效应是 Tierney 阶梯的低精度档","Deriving an effect from a test statistic ranks low on the Tierney precision hierarchy.","La reconstitution de l’effet à partir d’une statistique de test correspond à un niveau de faible précision dans la hiérarchie de Tierney.","Восстановление эффекта по тестовой статистике относится к низкому уровню точности по иерархии Tierney.","Derivar el efecto a partir de estadísticos de contraste corresponde a un nivel de baja precisión en la jerarquía de Tierney.","検定統計量から効果を逆算する方法は、Tierney の手法の優先順位では精度の低い段階に位置します。","Derivar o efeito a partir de estatísticas de teste corresponde a um nível de baixa precisão na hierarquia de Tierney.","Die Rückrechnung des Effekts aus einer Teststatistik entspricht einer Stufe geringer Präzision in der Hierarchie nach Tierney.","Извођење ефекта из тест статистике припада нижем нивоу прецизности у хијерархији Tierney.","검정 통계량으로 효과를 역산하는 방법은 Tierney의 방법별 우선순위에서 정밀도가 낮은 단계에 해당합니다."],
    ["p 值路径需要方向（direction）防止符号错误","When using a p-value, specify direction to avoid a sign error.","Pour la méthode fondée sur la valeur p, renseigner la direction de l’effet (direction) afin d’éviter une erreur de signe.","При вводе по значению p укажите направление (direction), чтобы избежать ошибки в знаке.","La vía del valor p requiere indicar la dirección (direction) para evitar errores de signo.","p 値を用いる場合は、符号の誤りを防ぐために方向（direction）を指定してください。","A via do valor p exige indicar a direção (direction) para evitar erros de sinal.","Beim Verfahren über den p-Wert die Effektrichtung (direction) angeben, um Vorzeichenfehler zu vermeiden.","При уносу на основу вредности p наведите смер (direction) да бисте избегли грешку у предзнаку.","p 값을 사용할 때는 부호 오류를 방지하기 위해 방향(direction)을 지정해야 합니다."],
    ["按 format_name 而定（t/d/p/F + n_t, n_c 等）","Depends on format_name (t/d/p/F + n_t, n_c, etc.).","Selon format_name (t/d/p/F + n_t, n_c, etc.)","Зависит от format_name (t/d/p/F + n_t, n_c и др.).","Depende de format_name (t/d/p/F + n_t, n_c, etc.).","format_name によって異なります（t/d/p/F + n_t, n_c など）。","Depende de format_name (t/d/p/F + n_t, n_c etc.).","Je nach format_name (t/d/p/F + n_t, n_c usw.)","Зависи од поља format_name (t/d/p/F + n_t, n_c и др.).","format_name에 따라 다릅니다(t/d/p/F + n_t, n_c 등)."],
    ["以 Fisher z 合成，展示时 tanh 反变换回 r","Pool on the Fisher z scale and apply tanh to convert back to r for display.","La synthèse utilise Fisher z. Pour l’affichage, la transformation inverse tanh restitue r.","Объединение выполняется на шкале Fisher z. Для отображения r применяется обратное преобразование tanh.","La síntesis usa Fisher z. Para mostrar los resultados se aplica la transformación inversa tanh y se recupera r.","Fisher z で統合し、表示時に tanh で逆変換して r に戻します。","A síntese usa Fisher z. Para exibir os resultados, aplica-se a transformação inversa tanh para recuperar r.","Die Synthese erfolgt mit Fisher z. Für die Anzeige wird mit tanh auf r zurücktransformiert.","Обједињавање се врши на скали Fisher z. За приказ коефицијента r примењује се инверзна трансформација tanh.","Fisher z로 통합하고 표시할 때 tanh로 역변환하여 r로 되돌립니다."],
    ["比值型 CI 一律按对数尺度正态近似反推 SE；scale 必须显式","For all ratio measures, derive the SE from the CI using a normal approximation on the log scale. Set scale explicitly.","Pour tous les CI de mesures relatives, la SE est déduite par approximation normale sur l’échelle logarithmique. Renseigner explicitement scale.","Для мер в виде отношений SE всегда восстанавливается по CI с помощью нормального приближения на логарифмической шкале. Поле scale необходимо заполнить явно.","Para todos los CI de razones, el SE se deriva mediante una aproximación normal en la escala logarítmica. Especifique scale de forma explícita.","比で表す効果指標の CI からは、常に対数尺度での正規近似を用いて SE を逆算します。scale を必ず明示してください。","Para todos os CI de razões, o SE é derivado por aproximação normal na escala logarítmica. Especifique scale de forma explícita.","Bei allen CI für Verhältnismaße wird der SE mit der Normalapproximation auf der logarithmischen Skala zurückgerechnet. Das Feld scale ausdrücklich angeben.","За мере изражене као односи SE се увек изводи из CI помоћу нормалне апроксимације на логаритамској скали. Вредност поља scale мора бити изричито наведена.","비로 나타내는 효과 지표의 CI에서는 항상 로그 척도의 정규근사로 SE를 역산합니다. scale을 반드시 명시하세요."],
    ["只接受报告为 Wald/正态近似的区间：ci_method 须为 wald_normal","Only intervals reported as Wald or normal approximations are accepted. Set ci_method to wald_normal.","Seuls les intervalles rapportés comme fondés sur l’approximation normale de Wald sont acceptés. Le champ ci_method doit valoir wald_normal.","Принимаются только интервалы, для которых в источнике указан метод Wald или нормальное приближение. В поле ci_method должно стоять wald_normal.","Solo se aceptan intervalos descritos como intervalos de Wald o de aproximación normal. El valor de ci_method debe ser wald_normal.","Wald 法による正規近似と明記された区間のみ使用できます。ci_method には wald_normal を指定してください。","Só são aceitos intervalos descritos como intervalos de Wald ou de aproximação normal. O valor de ci_method deve ser wald_normal.","Nur als Wald-Intervalle mit Normalapproximation ausgewiesene Intervalle sind zulässig. Das Feld ci_method muss den Wert wald_normal haben.","Прихватају се само интервали за које је у извору наведен метод Wald или нормална апроксимација. Поље ci_method мора имати вредност wald_normal.","Wald 정규근사로 산출했다고 보고된 구간만 사용할 수 있습니다. ci_method는 wald_normal로 지정해야 합니다."],
    ["由精确 p 值反推 SE 假设 Wald z 分布；估计等于零时不可识别","Deriving the SE from an exact p-value assumes the Wald z distribution. The SE cannot be identified when the estimate is zero.","Déduire la SE d’une valeur p exacte suppose la distribution de la statistique z de Wald. Si l’estimation vaut zéro, la SE n’est pas identifiable.","Восстановление SE по точному значению p предполагает нормальное распределение статистики Wald z. При нулевой оценке определить SE невозможно.","Derivar el SE a partir de un valor p exacto presupone la distribución de Wald z. Si la estimación es cero, no se puede identificar el SE.","正確な p 値から SE を逆算する際は、Wald z が標準正規分布に従うと仮定します。推定値が 0 の場合は特定できません。","Derivar o SE de um valor p exato pressupõe a distribuição de Wald z. Se a estimativa for zero, não é possível identificar o SE.","Die Rückrechnung des SE aus einem exakten p-Wert setzt die Verteilung der Wald-Statistik z voraus. Bei einem Schätzwert von null ist der SE nicht identifizierbar.","Извођење SE из тачне вредности p подразумева нормалну расподелу статистике Wald z. Ако је процена једнака нули, SE се не може одредити.","정확한 p 값으로 SE를 역산할 때는 Wald z가 표준정규분포를 따른다고 가정합니다. 추정값이 0이면 식별할 수 없습니다."],
    ["直录 SE 绕过任何换算，录入者需对尺度负责（比值型 SE 在对数尺度）","Entering the SE directly skips all conversions. Check the scale yourself. Ratio measures require a log-scale SE.","La saisie directe de la SE ne comporte aucune conversion. La personne qui saisit les données doit vérifier l’échelle. Pour les mesures relatives, saisir la SE sur l’échelle logarithmique.","При прямом вводе SE не преобразуется. Проверьте шкалу самостоятельно. Для мер в виде отношений вводите SE на логарифмической шкале.","El SE introducido directamente no se convierte. Quien lo introduce debe comprobar la escala. Para las razones, el SE debe estar en la escala logarítmica.","SE を直接入力する場合、変換は一切行いません。入力者が尺度を確認してください（比で表す効果指標の SE は対数尺度）。","O SE inserido diretamente não passa por conversão. Quem o insere deve verificar a escala. Para razões, o SE deve estar na escala logarítmica.","Bei direkter Eingabe des SE findet keine Umrechnung statt. Die eingebende Person ist für die korrekte Skala verantwortlich. Für Verhältnismaße ist der SE auf der logarithmischen Skala anzugeben.","При директном уносу SE се не трансформише. Сами проверите скалу. За мере изражене као односи унесите SE на логаритамској скали.","SE를 직접 입력하면 별도의 변환을 하지 않습니다. 입력자가 척도를 확인해야 합니다(비로 나타내는 효과 지표의 SE는 로그 척도)."],
    ["CI 按对数尺度正态近似反推 SE","Derive the SE from the CI using a normal approximation on the log scale.","La SE est déduite du CI par approximation normale sur l’échelle logarithmique.","SE восстанавливается по CI с помощью нормального приближения на логарифмической шкале.","El SE se deriva del CI mediante una aproximación normal en la escala logarítmica.","CI から対数尺度での正規近似を用いて SE を逆算します。","O SE é derivado do CI por aproximação normal na escala logarítmica.","Der SE wird aus dem CI mit der Normalapproximation auf der logarithmischen Skala zurückgerechnet.","SE се изводи из CI помоћу нормалне апроксимације на логаритамској скали.","CI에서 로그 척도의 정규근사로 SE를 역산합니다."],
    ["中位生存推导 HR 依赖指数假设与删失模式，是阶梯最低档；仅在无 HR±CI / O−E/V 时使用","Estimating HR from median survival depends on the exponential assumption and censoring pattern. It ranks lowest in the hierarchy. Use it only when neither HR±CI nor O−E/V is available.","Déduire le HR de la médiane de survie dépend de l’hypothèse d’une loi exponentielle et du profil de censure. Cette méthode occupe le dernier rang de la hiérarchie. Ne l’utiliser qu’en l’absence de HR±CI et de O−E/V.","Оценка HR по медиане времени выживания зависит от предположения об экспоненциальном распределении и характера цензурирования. Это самый низкий уровень точности. Используйте метод только при отсутствии и HR±CI, и O−E/V.","Derivar el HR de la mediana de supervivencia depende del supuesto exponencial y del patrón de censura. Es el nivel más bajo de la jerarquía. Úselo solo si no dispone de HR±CI ni de O−E/V.","生存期間中央値からの HR の推定は、指数分布の仮定と打ち切りのパターンに依存するため、優先順位が最も低い方法です。HR±CI / O−E/V のいずれも得られない場合に限り使用してください。","Derivar o HR da mediana de sobrevida depende do pressuposto de distribuição exponencial e do padrão de censura. É o nível mais baixo da hierarquia. Use esse método apenas se não houver HR±CI nem O−E/V.","Die Ableitung der HR aus der medianen Überlebenszeit hängt von der Annahme einer Exponentialverteilung und vom Zensierungsmuster ab. Dieses Verfahren steht auf der niedrigsten Stufe der Hierarchie. Nur verwenden, wenn weder HR±CI noch O−E/V vorliegen.","Процена HR на основу медијане времена преживљавања зависи од претпоставке о експоненцијалној расподели и обрасца цензурисања. То је најнижи ниво прецизности. Метод користите само ако нису доступни ни HR±CI ни O−E/V.","생존기간 중앙값에서 HR을 추정하는 방법은 지수분포 가정과 중도절단 양상에 따라 달라지므로 우선순위가 가장 낮습니다. HR±CI / O−E/V를 모두 구할 수 없을 때만 사용하세요."],
    ["必须记录时间单位与来源溯源，防止单位错配","Record the time unit and source details to prevent unit mismatches.","Consigner l’unité de temps et la provenance des données pour éviter toute discordance d’unités.","Укажите единицу времени и точное место в источнике, чтобы избежать несоответствия единиц.","Registre la unidad de tiempo y la procedencia de los datos para evitar discrepancias entre unidades.","単位の取り違えを防ぐため、時間の単位と出典を追跡できる情報を必ず記録してください。","Registre a unidade de tempo e a procedência dos dados para evitar divergências entre unidades.","Zeiteinheit und Datenherkunft dokumentieren, um Unstimmigkeiten bei den Einheiten zu vermeiden.","Наведите јединицу времена и тачно место у извору да бисте избегли неслагање јединица мере.","단위 불일치를 방지하려면 시간 단위와 출처를 추적할 수 있는 정보를 반드시 기록하세요."],
    ["两臂中位生存与随访/时间单位及来源溯源字段","Median survival for both arms, follow-up, time units and source details","Champs pour la survie médiane dans les deux bras, le suivi, l’unité de temps et la provenance des données","Медианы времени выживания в обеих группах, срок наблюдения, единица времени и поля для указания источника данных","Mediana de supervivencia de ambos brazos, seguimiento, unidad de tiempo y campos de procedencia de los datos","両群の生存期間中央値、追跡期間と時間単位、出典を追跡するための項目","Mediana de sobrevida dos dois braços, acompanhamento, unidade de tempo e campos de procedência dos dados","Felder für die mediane Überlebenszeit beider Studienarme, Nachbeobachtung, Zeiteinheit und Datenherkunft","Медијане времена преживљавања у обе групе, трајање праћења, јединица времена и поља за навођење извора података","두 군의 생존기간 중앙값, 추적 관찰 기간과 시간 단위, 출처 추적 필드"],
    ["oe_definition 与 direction 必须逐字匹配约定，防止符号反转","The values of oe_definition and direction must exactly match the specified convention to avoid reversing the sign.","Les valeurs de oe_definition et de direction doivent correspondre exactement aux conventions pour éviter une inversion du signe.","Значения oe_definition и direction должны в точности соответствовать принятому соглашению, чтобы знак не изменился на противоположный.","Los valores de oe_definition y direction deben coincidir exactamente con la convención establecida para evitar invertir el signo.","符号の反転を防ぐため、oe_definition と direction は規定の表記と一字一句一致させてください。","Os valores de oe_definition e direction devem corresponder exatamente à convenção estabelecida para evitar a inversão do sinal.","Die Werte für oe_definition und direction müssen exakt den vereinbarten Vorgaben entsprechen, um eine Vorzeichenumkehr zu vermeiden.","Вредности oe_definition и direction морају се дословно поклапати са усвојеном конвенцијом да би се избегла промена предзнака.","부호가 뒤바뀌지 않도록 oe_definition과 direction을 규정된 표기와 정확히 일치시켜야 합니다."],
    ["O−E/V 是试验内已汇总的精确对比，属可直接合成的高精度档","O−E/V gives a precise contrast already summarized within the trial. It ranks high in precision and can be pooled directly.","O−E/V est un contraste exact déjà calculé au sein de l’essai. Il relève d’un niveau de précision élevé et peut être directement intégré à la synthèse.","O−E/V — точный контраст, уже рассчитанный по данным испытания. Он относится к высокому уровню точности и пригоден для прямого объединения.","O−E/V es un contraste exacto ya resumido dentro del ensayo. Pertenece al nivel de alta precisión y se puede combinar directamente.","O−E/V は試験内で集計済みの精密な対比です。精度が高く、直接統合できます。","O−E/V é um contraste exato já resumido no ensaio. Pertence ao nível de alta precisão e pode ser combinado diretamente.","O−E/V ist ein bereits innerhalb der Studie zusammengefasster exakter Kontrast. Er gehört zu einer hohen Präzisionsstufe und kann direkt in die Synthese eingehen.","O−E/V је прецизан контраст већ израчунат на основу података испитивања. Припада високом нивоу прецизности и може се директно обједињавати.","O−E/V는 시험 내에서 이미 집계된 정밀한 대비값입니다. 정밀도가 높아 직접 통합할 수 있습니다."],
    ["要求两臂事件数均为正（零事件不适用）","Both arms must have a positive event count. Arms with zero events are ineligible.","Le nombre d’événements doit être strictement positif dans chacun des deux bras. La méthode ne s’applique pas en l’absence d’événements dans un bras.","В каждой группе должно быть хотя бы одно событие. Метод неприменим при нулевом числе событий.","El número de eventos debe ser positivo en ambos brazos. No se admiten brazos sin eventos.","両群ともイベント数が正である必要があります（イベント数が 0 の場合は使用できません）。","O número de eventos deve ser positivo nos dois braços. Não são aceitos braços sem eventos.","In beiden Studienarmen muss die Ereigniszahl positiv sein. Bei null Ereignissen in einem Arm ist das Verfahren nicht anwendbar.","У свакој групи мора бити бар један догађај. Метод није применљив ако је број догађаја једнак нули.","두 군 모두 사건 수가 양수여야 합니다(사건 수가 0이면 사용 불가)."],
    ["method（exact / mid-p）必须显式；精确区间路径用于极小样本，录入前核对 CI 口径","Set method explicitly to exact or mid-p. Exact intervals are intended for very small samples. Check the CI definition before entry.","Spécifier explicitement method (exact / mid-p). La méthode des intervalles exacts vise les très petits échantillons. Vérifier la méthode de calcul du CI avant la saisie.","Явно задайте method (exact / mid-p). Точные интервалы предназначены для очень малых выборок. Перед вводом проверьте метод расчёта CI.","Especifique method (exact / mid-p). La vía del intervalo exacto se usa para muestras muy pequeñas. Verifique el método del CI antes de introducir los datos.","method（exact / mid-p）を必ず明示してください。正確法による区間推定は標本が極めて小さい場合に用います。入力前に CI の算出方法を確認してください。","Especifique method (exact / mid-p). A via do intervalo exato é usada para amostras muito pequenas. Verifique o método do CI antes de inserir os dados.","Den Wert für method (exact / mid-p) ausdrücklich angeben. Das Verfahren für exakte Intervalle ist für sehr kleine Stichproben vorgesehen. Vor der Eingabe die Berechnungsmethode des CI prüfen.","Изричито наведите method (exact / mid-p). Тачни интервали су намењени веома малим узорцима. Пре уноса проверите метод израчунавања CI.","method(exact / mid-p)를 반드시 명시하세요. 정확법에 의한 구간 추정은 표본이 매우 작을 때 사용합니다. 입력 전에 CI 산출 방법을 확인하세요."],
    ["RATE_RATIO (exact CI)","RATE_RATIO (exact CI)","RATE_RATIO (CI exact)","RATE_RATIO (точный CI)","RATE_RATIO (CI exacto)","RATE_RATIO（正確信頼区間、exact CI）","RATE_RATIO (CI exato)","RATE_RATIO (exaktes CI mit der Methode „exact“)","RATE_RATIO (тачан CI)","RATE_RATIO(정확 신뢰구간, exact CI)"],
    ["连续性校正必须显式选择；双零/全事件研究对相对效应无信息，应保存原始计数","Explicitly choose a continuity correction. Studies with no events in either arm or events in all participants in both arms provide no information on relative effects. Retain the raw counts.","Choisir explicitement la correction de continuité. Les études où aucun participant ou tous les participants des deux bras présentent l’événement n’informent pas sur l’effet relatif. Conserver les effectifs bruts.","Явно выберите поправку на непрерывность. Исследования, в которых события не было ни у кого или оно произошло у всех в обеих группах, не дают информации об относительном эффекте. Сохраните исходные числа событий и участников.","Seleccione explícitamente la corrección de continuidad. Los estudios sin eventos en ambos brazos o con eventos en todos los participantes de ambos brazos no aportan información sobre el efecto relativo. Conserve los recuentos originales.","連続性補正を必ず明示的に選択してください。両群ともイベントが 0 件の研究や、両群の全員にイベントが生じた研究からは相対効果の情報が得られません。元の度数を保存してください。","Selecione explicitamente a correção de continuidade. Estudos sem eventos em ambos os braços ou com eventos em todos os participantes de ambos os braços não fornecem informação sobre o efeito relativo. Preserve as contagens originais.","Die Kontinuitätskorrektur ausdrücklich auswählen. Studien, in denen das Ereignis in beiden Armen bei niemandem oder bei allen eintritt, liefern keine Information zum relativen Effekt. Die ursprünglichen Ereigniszahlen aufbewahren.","Изричито изаберите корекцију за континуитет. Студије у којима ниједан учесник није имао догађај или су га имали сви учесници у обе групе не дају информације о релативном ефекту. Сачувајте изворне бројеве догађаја и учесника.","연속성 보정을 반드시 명시적으로 선택하세요. 두 군 모두 사건 수가 0이거나 두 군의 모든 참여자에게 사건이 발생한 연구는 상대효과에 관한 정보를 제공하지 않습니다. 원래의 사건 수와 참여자 수를 보존하세요."],
    ["校正后的 SE 已非纯计数似然，比直接臂级计数低一档","The corrected SE no longer comes from the count likelihood alone and ranks one level below direct arm-level counts.","La SE corrigée ne repose plus uniquement sur la vraisemblance des effectifs. Elle se situe un niveau en dessous de la saisie directe des effectifs par bras.","После поправки SE уже не определяется одной лишь функцией правдоподобия для исходных частот. Точность на один уровень ниже, чем при прямом вводе частот по группам.","El SE corregido ya no se basa exclusivamente en la verosimilitud de los recuentos. Se sitúa un nivel por debajo de los recuentos directos por brazo.","補正後の SE は度数の尤度だけに基づくものではなく、各群の度数を直接用いる方法より精度が 1 段階低くなります。","O SE corrigido deixa de se basear exclusivamente na verossimilhança das contagens. Fica um nível abaixo das contagens diretas por braço.","Der korrigierte SE beruht nicht mehr allein auf der Likelihood der Zähldaten. Er liegt eine Stufe unter der direkten Eingabe der Häufigkeiten je Studienarm.","Након корекције SE више не зависи само од функције веродостојности за изворне учесталости. Прецизност је за један ниво нижа него при директном уносу учесталости по групама.","보정한 SE는 관측 빈도의 우도만을 근거로 하지 않으므로 각 군의 빈도를 직접 사용하는 방법보다 정밀도가 한 단계 낮습니다."],
    ["设计效应调整降低精度（阶梯第 4 档）；ICC 来源必须登记","Adjusting for the design effect lowers precision to level 4. Record the source of the ICC.","L’ajustement pour l’effet du plan d’étude réduit la précision (niveau 4 de la hiérarchie). Consigner impérativement la source de l’ICC.","Поправка на дизайн-эффект снижает точность до уровня 4. Обязательно укажите источник ICC.","El ajuste por efecto de diseño reduce la precisión (nivel 4 de la jerarquía). Registre la fuente del ICC.","デザイン効果による調整で精度が低下します（第 4 段階）。ICC の出典を必ず記録してください。","O ajuste pelo efeito do desenho reduz a precisão (nível 4 da hierarquia). Registre a fonte do ICC.","Die Adjustierung für den Designeffekt verringert die Präzision (Stufe 4 der Hierarchie). Die Quelle des ICC muss dokumentiert werden.","Корекција за ефекат дизајна смањује прецизност на ниво 4. Обавезно наведите извор ICC.","설계 효과를 보정하면 정밀도가 낮아집니다(4단계). ICC의 출처를 반드시 기록하세요."],
    ["analysis_status 必须显式，防止重复调整","Set analysis_status explicitly to avoid adjusting twice.","Renseigner explicitement analysis_status pour éviter un double ajustement.","Явно укажите analysis_status, чтобы не применить поправку повторно.","Especifique analysis_status de forma explícita para evitar un doble ajuste.","重複して調整しないよう、analysis_status を必ず明示してください。","Especifique analysis_status de forma explícita para evitar um ajuste duplo.","Den Wert für analysis_status ausdrücklich angeben, um eine doppelte Adjustierung zu vermeiden.","Изричито наведите analysis_status да се корекција не би применила два пута.","중복 보정을 방지하려면 analysis_status를 반드시 명시하세요."],
    ["clusters、icc(+source)、analysis_status、arm 级 mean/sd 或 events","clusters, icc (+source), analysis_status, and arm-level mean/sd or events","clusters, icc(+source), analysis_status, puis mean/sd ou events par bras (arm)","clusters, icc(+source), analysis_status, а также mean/sd или events для каждой группы (arm)","clusters, icc(+source), analysis_status y, por brazo (arm), mean/sd o events","clusters、icc(+source)、analysis_status、各群（arm）の mean/sd または events","clusters, icc(+source), analysis_status e, por braço (arm), mean/sd ou events","clusters, icc(+source), analysis_status sowie mean/sd oder events je Studienarm (arm)","clusters, icc(+source), analysis_status и mean/sd или events за сваку групу (arm)","clusters, icc(+source), analysis_status, 각 군(arm)의 mean/sd 또는 events"],
    ["按 outcome_type：MD（连续）/ RR、OR、RD（二分类）","By outcome_type: MD for continuous outcomes, RR, OR or RD for binary outcomes","Selon outcome_type, MD pour les résultats continus ou RR, OR, RD pour les résultats binaires","В зависимости от outcome_type — MD для непрерывных исходов или RR, OR, RD для бинарных.","Según outcome_type, MD para desenlaces continuos y RR, OR o RD para desenlaces binarios.","outcome_type に応じて MD（連続値）または RR、OR、RD（二値）","Conforme outcome_type, MD para desfechos contínuos e RR, OR ou RD para desfechos binários.","Je nach outcome_type MD für stetige Ergebnisse oder RR, OR, RD für binäre Ergebnisse","У зависности од поља outcome_type — MD за континуиране исходе или RR, OR, RD за бинарне.","outcome_type에 따라 MD(연속형) 또는 RR, OR, RD(이분형)"],
    ["变大小整群用精确权重；同样不得与未调整臂级数据混池","Use exact weights for clusters of different sizes. Keep these estimates separate from unadjusted arm-level data when pooling.","Pour des grappes de tailles variables, utiliser des poids exacts. Ne pas combiner ces données avec des données par bras non ajustées.","При разных размерах кластеров используются точные веса. Эти оценки также нельзя объединять с нескорректированными данными по группам.","Para conglomerados de tamaño variable se usan pesos exactos. Estos datos tampoco se pueden combinar con datos por brazo sin ajustar.","クラスターのサイズが異なる場合は正確な重みを用います。この場合も未調整の群別データとは一緒に統合できません。","Para conglomerados de tamanho variável, usam-se pesos exatos. Esses dados também não podem ser combinados com dados por braço sem ajuste.","Bei unterschiedlich großen Clustern exakte Gewichte verwenden. Auch diese Daten dürfen nicht mit unadjustierten Daten auf Studienarmebene gepoolt werden.","За кластере различитих величина користе се тачни пондери. Ни ове процене се не смеју обједињавати са некоригованим подацима по групама.","군집 크기가 다르면 정확한 가중치를 사용합니다. 이 경우에도 보정하지 않은 군별 자료와 함께 통합할 수 없습니다."],
    ["DTA 走独立的 binomial-normal 流程，不进入逆方差效应表；不要把 DOR 存入 RR/OR 族","DTA uses a separate binomial-normal model outside the inverse-variance effect table. Do not store DOR in the RR/OR family.","Les données DTA suivent une procédure binomiale-normale (binomial-normal) distincte et ne figurent pas dans le tableau des effets pondérés par l’inverse de la variance. Ne pas enregistrer le DOR dans la famille RR/OR.","Для DTA используется отдельная процедура binomial-normal. Данные не включаются в таблицу эффектов со взвешиванием по обратной дисперсии. Не сохраняйте DOR в семействе RR/OR.","El análisis DTA sigue un proceso binomial-normal independiente y no entra en la tabla de efectos por varianza inversa. No guarde el DOR en la familia RR/OR.","DTA には専用の binomial-normal 解析を用い、逆分散法の効果量表には含めません。DOR を RR/OR の区分に保存しないでください。","A análise DTA segue um processo binomial-normal independente e não entra na tabela de efeitos por variância inversa. Não salve o DOR na família RR/OR.","DTA-Daten werden separat mit dem binomial-normal-Modell ausgewertet und nicht in die Effekttabelle mit inverser Varianzgewichtung aufgenommen. Den DOR nicht in der Familie RR/OR speichern.","За DTA се користи засебан поступак binomial-normal. Подаци се не уносе у табелу ефеката са пондерисањем инверзном варијансом. Не чувајте DOR у породици RR/OR.","DTA에는 별도의 binomial-normal 분석 절차를 사용하며 역분산법 효과크기 표에는 포함하지 않습니다. DOR을 RR/OR 유형으로 저장하지 마세요."],
    ["敏感度/特异度/DOR（DTA 专用流程）","Sensitivity, specificity and DOR (dedicated DTA analysis)","Sensibilité / spécificité / DOR (procédure dédiée à la DTA)","Чувствительность / специфичность / DOR (отдельная процедура DTA)","Sensibilidad/especificidad/DOR (proceso específico de DTA)","感度・特異度・DOR（DTA 専用の解析手順）","Sensibilidade/especificidade/DOR (processo específico de DTA)","Sensitivität / Spezifität / DOR (eigenes DTA-Verfahren)","Осетљивост / специфичност / DOR (засебан поступак за DTA)","민감도/특이도/DOR(DTA 전용 분석 절차)"],
    ["各剂量对比需完整协方差矩阵；合成走专用剂量流程，不入通用效应表","A complete covariance matrix is required for the dose contrasts. Pool them in the dedicated dose analysis and keep them out of the general effect table.","Les contrastes entre doses nécessitent une matrice de covariance complète. Utiliser la procédure de synthèse dédiée aux doses, sans inscrire les contrastes dans le tableau général des effets.","Для всех дозовых контрастов нужна полная ковариационная матрица. Объединение выполняется в отдельной процедуре анализа доз. Данные не включаются в общую таблицу эффектов.","Los contrastes de dosis requieren una matriz de covarianzas completa. La síntesis sigue un proceso específico para dosis y no entra en la tabla general de efectos.","各用量の対比には完全な共分散行列が必要です。統合には用量解析専用の手順を用い、汎用の効果量表には含めません。","Os contrastes de dose exigem uma matriz de covariâncias completa. A síntese segue um processo específico para doses e não entra na tabela geral de efeitos.","Für die Dosiskontraste ist eine vollständige Kovarianzmatrix erforderlich. Die Synthese erfolgt im speziellen Dosisverfahren. Die Kontraste gehören nicht in die allgemeine Effekttabelle.","За све контрасте доза потребна је потпуна матрица коваријанси. Обједињавање се врши у засебном поступку анализе доза. Подаци се не уносе у општу табелу ефеката.","각 용량의 대비에는 완전한 공분산 행렬이 필요합니다. 통합에는 용량 분석 전용 절차를 사용하며 일반 효과크기 표에는 포함하지 않습니다."],
    ["剂量-反应对比（专用曲线流程）","Dose–response contrasts (dedicated curve analysis)","Contrastes dose-réponse (procédure dédiée aux courbes)","Контрасты «доза — ответ» (отдельная процедура построения кривой)","Contrastes de dosis-respuesta (proceso específico para curvas)","用量反応の対比（専用の曲線解析手順）","Contrastes de dose-resposta (processo específico para curvas)","Dosis-Wirkungs-Kontraste (spezielles Verfahren für Kurven)","Контрасти доза–одговор (засебан поступак за криву)","용량-반응 대비(전용 곡선 분석 절차)"],
    ["臂级连续数据有多条并列路径：MD（同工具）/ SMD（跨工具，Hedges g）/ LOG_ROM（比率假设）/ Glass Δ（对照 SD 悬殊）——按尺度假设逐研究选定一种，并在 protocol 记录选择规则。","For continuous arm-level data, choose one method per study according to the scale assumptions. Use MD for the same instrument, SMD (Hedges g) across instruments, LOG_ROM under the ratio assumption, or Glass Δ when the control SD differs markedly. Document the selection rule in the protocol.","Pour les données continues par bras, plusieurs méthodes sont possibles. Utiliser la MD avec un même instrument, la SMD avec des instruments différents (Hedges g), LOG_ROM sous l’hypothèse d’un rapport ou Glass Δ si la SD du groupe témoin diffère fortement de celle de l’autre bras. Choisir une seule méthode par étude selon les hypothèses d’échelle et consigner la règle de choix dans le protocole (protocol).","Для непрерывных данных по группам доступны MD (один инструмент), SMD (разные инструменты, Hedges g), LOG_ROM (предположение о шкале отношений) и Glass Δ (SD контрольной группы сильно отличается). Выберите один вариант для каждого исследования с учётом предположений о шкале. Зафиксируйте правило выбора в протоколе.","Los datos continuos por brazo admiten varias opciones. Use MD para el mismo instrumento, SMD para instrumentos distintos (Hedges g), LOG_ROM si se supone una escala de razón o Glass Δ si la SD del grupo de control difiere mucho de la del otro brazo. Elija una opción por estudio según los supuestos de escala y documente la regla de selección en el protocolo.","群別の連続データには、MD（同じ測定用具）、SMD（異なる測定用具、Hedges g）、LOG_ROM（比を仮定）、Glass Δ（対照群と他群で SD が大きく異なる場合）が使えます。尺度に関する仮定に応じて研究ごとに 1 つを選び、選択基準を研究計画書（protocol）に記録してください。","Os dados contínuos por braço permitem várias opções. Use MD para o mesmo instrumento, SMD para instrumentos diferentes (Hedges g), LOG_ROM se for pressuposta uma escala de razão ou Glass Δ se o SD do grupo controle diferir muito do outro braço. Escolha uma opção por estudo conforme os pressupostos de escala e documente a regra de seleção no protocolo.","Für stetige Daten je Studienarm stehen mehrere Verfahren zur Wahl. MD bei gleichem Messinstrument, SMD bei unterschiedlichen Instrumenten (Hedges g), LOG_ROM bei Annahme eines Verhältnisses oder Glass Δ bei stark abweichender SD der Kontrollgruppe. Je Studie anhand der Skalenannahmen ein Verfahren wählen und die Auswahlregel im Protokoll (protocol) dokumentieren.","За континуиране податке по групама доступни су MD (исти инструмент), SMD (различити инструменти, Hedges g), LOG_ROM (претпоставка о скали односа) и Glass Δ (SD контролне групе се знатно разликује). За сваку студију изаберите једну могућност у складу са претпоставкама о скали. Забележите правило избора у протоколу.","군별 연속형 자료에는 MD(동일한 측정 도구), SMD(서로 다른 측정 도구, Hedges g), LOG_ROM(비율 가정), Glass Δ(대조군과 다른 군의 SD 차이가 큰 경우)를 사용할 수 있습니다. 척도에 관한 가정에 따라 연구별로 한 가지를 선택하고 선택 기준을 연구계획서(protocol)에 기록하세요."],
    ["两臂计数可产生 RR / OR / RD 多条并列路径：事件少见优先 OR/RR（对数尺度），绝对差优先 RD；零格研究走 zero_cell_binary 路径并登记校正。","Two-arm counts yield RR, OR or RD. Prefer OR/RR on the log scale for rare events and RD for absolute differences. For studies with zero cells, use zero_cell_binary and record the correction.","Les effectifs des deux bras permettent de calculer RR / OR / RD. Pour les événements rares, privilégier OR/RR sur l’échelle logarithmique. Pour les différences absolues, privilégier la RD. En présence de cellules nulles, utiliser zero_cell_binary et consigner la correction.","По частотам в двух группах можно рассчитать RR / OR / RD. Для редких событий предпочтительны OR/RR на логарифмической шкале, для абсолютной разности — RD. Если есть нулевые ячейки, используйте zero_cell_binary и укажите поправку.","Los recuentos de dos brazos permiten calcular RR / OR / RD. Para eventos infrecuentes, dé prioridad a OR/RR en la escala logarítmica. Para diferencias absolutas, dé prioridad a RD. Si hay celdas con cero, use zero_cell_binary y registre la corrección.","2 群の度数から RR / OR / RD を算出できます。イベントがまれな場合は OR/RR（対数尺度）を、絶対差を重視する場合は RD を優先してください。度数が 0 のセルがある研究では zero_cell_binary を使用し、補正方法を記録してください。","As contagens de dois braços permitem calcular RR / OR / RD. Para eventos raros, priorize OR/RR na escala logarítmica. Para diferenças absolutas, priorize RD. Se houver células com zero, use zero_cell_binary e registre a correção.","Aus den Häufigkeiten zweier Studienarme lassen sich RR / OR / RD berechnen. Bei seltenen Ereignissen OR/RR auf der logarithmischen Skala bevorzugen, bei absoluten Differenzen RD. Für Studien mit Nullzellen zero_cell_binary verwenden und die Korrektur dokumentieren.","Из учесталости у две групе могу се израчунати RR / OR / RD. За ретке догађаје предност имају OR/RR на логаритамској скали, а за апсолутну разлику RD. Ако има ћелија са нулом, користите zero_cell_binary и забележите корекцију.","두 군의 빈도로 RR / OR / RD를 산출할 수 있습니다. 사건이 드물면 OR/RR(로그 척도)을, 절대 차이를 구하려면 RD를 우선 사용하세요. 빈도가 0인 셀이 있는 연구에는 zero_cell_binary를 사용하고 보정 방법을 기록하세요."],
    ["配对/变化分数 MD 与独立两臂 MD 不能直接混入同一逆方差合成（相关性未建模）；如需合并，使用 dependent_synthesis 的多臂/相关流程。","Do not directly pool paired or change-score MD with independent two-arm MD using inverse variance because the correlation is unmodeled. To combine them, use the multi-arm or correlated-effects procedure in dependent_synthesis.","Les MD appariées ou fondées sur des scores de changement ne peuvent pas être combinées directement avec les MD de deux bras indépendants dans une même synthèse par l’inverse de la variance, car la corrélation n’est pas modélisée. Pour les combiner, utiliser la procédure de dependent_synthesis pour les études à plusieurs bras ou les données corrélées.","MD для парных данных или показателей изменения нельзя напрямую объединять с MD для двух независимых групп методом обратной дисперсии, поскольку он не учитывает корреляцию. Для объединения используйте процедуру анализа нескольких групп или коррелированных данных в dependent_synthesis.","Las MD de datos pareados o de puntuaciones de cambio no se pueden combinar directamente con las MD de dos brazos independientes en una misma síntesis por varianza inversa porque no se modela la correlación. Para combinarlas, use el proceso de múltiples brazos o de efectos correlacionados de dependent_synthesis.","相関をモデル化していないため、対応のあるデータや変化量の MD と独立した 2 群の MD を、同じ逆分散法の解析で直接統合することはできません。統合する場合は dependent_synthesis の多群・相関データ用の手順を使用してください。","As MD de dados pareados ou de escores de mudança não podem ser combinadas diretamente com as MD de dois braços independentes na mesma síntese por variância inversa porque a correlação não é modelada. Para combiná-las, use o processo de múltiplos braços ou de efeitos correlacionados de dependent_synthesis.","Gepaarte MD oder MD von Veränderungswerten dürfen nicht direkt mit MD aus zwei unabhängigen Studienarmen in einer invers varianzgewichteten Synthese gepoolt werden, da die Korrelation nicht modelliert wird. Für die gemeinsame Synthese das Verfahren für mehrere Studienarme oder korrelierte Daten in dependent_synthesis verwenden.","MD за упарене податке или скорове промене не сме се директно обједињавати са MD за две независне групе методом инверзне варијансе јер се корелација не узима у обзир. За обједињавање користите поступак за више група или корелисане податке у модулу dependent_synthesis.","상관관계를 모형에 반영하지 않았으므로 대응 자료 또는 변화 점수의 MD와 독립된 두 군의 MD를 같은 역분산 분석에서 직접 통합할 수 없습니다. 통합하려면 dependent_synthesis의 다군·상관 자료 분석 절차를 사용하세요."],
    ["配对 2×2（PAIRED_OR）与独立两臂（RR/OR）属不同效应族，注册表会拦截混池；分别合成后再做叙述性比较。","Paired 2×2 tables (PAIRED_OR) and independent two-arm data (RR/OR) belong to different effect families. The registry prevents pooling across families. Pool each separately, then compare the results narratively.","Les données appariées 2×2 (PAIRED_OR) et celles de deux bras indépendants (RR/OR) relèvent de familles d’effets différentes. Le registre empêche leur combinaison. Effectuer deux synthèses distinctes, puis comparer les résultats de façon narrative.","Парные таблицы 2×2 (PAIRED_OR) и данные двух независимых групп (RR/OR) относятся к разным семействам эффектов. Реестр блокирует их совместное объединение. Обобщите данные каждого типа отдельно и сравните результаты описательно.","Las tablas 2×2 pareadas (PAIRED_OR) y los dos brazos independientes (RR/OR) corresponden a familias de efectos distintas. El registro impide combinarlas. Haga la síntesis por separado y luego una comparación narrativa.","対応のある 2×2 表（PAIRED_OR）と独立した 2 群（RR/OR）では効果指標の種類が異なるため、レジストリによって一括統合がブロックされます。別々に統合したうえで、結果を記述的に比較してください。","As tabelas 2×2 pareadas (PAIRED_OR) e os dois braços independentes (RR/OR) correspondem a famílias de efeitos distintas. O registro impede sua combinação. Faça a síntese separadamente e depois uma comparação narrativa.","Gepaarte 2×2-Daten (PAIRED_OR) und Daten aus zwei unabhängigen Studienarmen (RR/OR) gehören zu unterschiedlichen Effektfamilien. Das Register verhindert gemeinsames Pooling. Getrennte Synthesen durchführen und die Ergebnisse anschließend narrativ vergleichen.","Упарене табеле 2×2 (PAIRED_OR) и подаци две независне групе (RR/OR) припадају различитим породицама ефеката. Регистар спречава њихово заједничко обједињавање. Обједините податке сваког типа засебно, а затим описно упоредите резултате.","대응 2×2 표(PAIRED_OR)와 독립된 두 군(RR/OR)은 효과 지표 유형이 달라 레지스트리에서 일괄 통합을 차단합니다. 각각 통합한 후 결과를 서술적으로 비교하세요."],
    ["同一 HR 族内可混录入方法（注册表按 measure 校验），但逐研究选精度最高的可用形状，并在录入字段中保留 entry_method 以便审计。","Entry methods may vary within the HR family. The registry checks measure. For each study, choose the most precise available data format and retain entry_method in the input fields for auditing.","Différentes méthodes de saisie peuvent coexister dans la famille HR. Le registre vérifie le champ measure. Pour chaque étude, choisir la forme disponible la plus précise et conserver entry_method dans les champs de saisie pour l’audit.","В семействе HR допускаются разные способы ввода. Реестр проверяет совместимость по полю measure. Для каждого исследования выбирайте наиболее точный из доступных форматов и сохраняйте entry_method в полях ввода для последующей проверки.","En una misma familia HR se admiten distintos métodos de entrada. El registro valida el campo measure. Elija para cada estudio el formato disponible de mayor precisión y conserve entry_method en los campos de entrada para la auditoría.","同じ HR 区分では異なる入力方法を併用できます（レジストリが measure に基づいて検証します）。各研究で利用可能な形式のうち最も精度の高いものを選び、監査用に入力項目の entry_method を残してください。","Na mesma família HR, são aceitos diferentes métodos de entrada. O registro valida o campo measure. Escolha para cada estudo o formato disponível de maior precisão e mantenha entry_method nos campos de entrada para auditoria.","Innerhalb der HR-Familie sind unterschiedliche Eingabemethoden zulässig. Das Register prüft den Wert von measure. Je Studie die präziseste verfügbare Form wählen und entry_method für die spätere Prüfung in den Eingabefeldern beibehalten.","У породици HR дозвољени су различити начини уноса. Регистар проверава компатибилност према пољу measure. За сваку студију изаберите најпрецизнији доступан формат и сачувајте entry_method у пољима за унос ради накнадне провере.","같은 HR 유형 안에서는 여러 입력 방법을 함께 사용할 수 있습니다(레지스트리가 measure를 기준으로 검증). 연구마다 이용 가능한 형식 중 정밀도가 가장 높은 것을 선택하고 감사용으로 입력 필드에 entry_method를 남겨 두세요."],
    ["同一研究同时报告 HR±CI 与中位生存时，用 HR±CI（阶梯第 2 档）而非中位生存推导（第 5 档）。","When a study reports both HR±CI and median survival, use HR±CI (level 2) in preference to an estimate derived from median survival (level 5).","Si une étude rapporte à la fois HR±CI et la médiane de survie, utiliser HR±CI (niveau 2 de la hiérarchie). La dérivation à partir de la médiane de survie relève du niveau 5.","Если исследование сообщает и HR±CI, и медиану времени выживания, используйте HR±CI (уровень точности 2). Расчёт по медиане относится к уровню 5.","Si el mismo estudio informa tanto HR±CI como la mediana de supervivencia, use HR±CI (nivel 2 de la jerarquía) en lugar de derivar el HR de la mediana (nivel 5).","同じ研究で HR±CI と生存期間中央値の両方が報告されている場合は、HR±CI（第 2 段階）を使用してください。生存期間中央値からの推定は第 5 段階です。","Se o mesmo estudo apresentar HR±CI e mediana de sobrevida, use HR±CI (nível 2 da hierarquia) em vez de derivar o HR da mediana (nível 5).","Berichtet dieselbe Studie sowohl HR±CI als auch die mediane Überlebenszeit, HR±CI verwenden (Stufe 2 der Hierarchie). Die Ableitung aus der medianen Überlebenszeit entspricht Stufe 5.","Ако су у студији наведени и HR±CI и медијана времена преживљавања, користите HR±CI (ниво прецизности 2). Процена на основу медијане припада нивоу 5.","같은 연구에서 HR±CI와 생존기간 중앙값을 모두 보고한 경우에는 HR±CI(2단계)를 사용하세요. 생존기간 중앙값에서 추정하는 방법은 5단계입니다."],
    ["log-rank p 不能用于仅接受 Wald p 的 SE 换算。请查找同一研究的 HR±CI 或 O−E/V；仅有 log-rank p 时无法据此录入可合并效应。","A log-rank p-value cannot be used to derive an SE when the conversion requires a Wald p-value. Look for HR±CI or O−E/V in the same study. A log-rank p-value alone is insufficient to enter an effect for pooling.","La valeur p du test du log-rank ne convient pas à une conversion en SE qui exige une valeur p de Wald. Rechercher HR±CI ou O−E/V dans la même étude. La seule valeur p du test du log-rank ne permet pas de saisir un effet utilisable dans la synthèse.","Для расчёта SE, требующего Wald p, нельзя использовать log-rank p. Найдите HR±CI или O−E/V для того же исследования. Одного log-rank p недостаточно, чтобы ввести эффект, пригодный для объединения.","El valor p de log-rank no sirve para calcular el SE cuando solo se admite el valor p de Wald. Busque HR±CI u O−E/V en el mismo estudio. Si solo dispone del valor p de log-rank, no puede introducir a partir de él un efecto apto para la síntesis.","log-rank p は、Wald p のみを受け付ける SE の換算には使用できません。同じ研究の HR±CI または O−E/V を探してください。log-rank p しかない場合は、その値から統合可能な効果量を入力することはできません。","O valor p de log-rank não serve para calcular o SE quando só se aceita o valor p de Wald. Procure HR±CI ou O−E/V no mesmo estudo. Se houver apenas o valor p de log-rank, não é possível usá-lo para inserir um efeito elegível para a síntese.","Der p-Wert des log-rank-Tests ist für eine Umrechnung in den SE, die einen Wald-p-Wert voraussetzt, ungeeignet. In derselben Studie nach HR±CI oder O−E/V suchen. Liegt nur der p-Wert des log-rank-Tests vor, lässt sich daraus kein für die Synthese geeigneter Effekt eingeben.","За израчунавање SE које захтева Wald p не сме се користити log-rank p. Потражите HR±CI или O−E/V за исту студију. Само log-rank p није довољно за унос ефекта погодног за обједињавање.","log-rank p는 Wald p만 허용하는 SE 환산에 사용할 수 없습니다. 같은 연구의 HR±CI 또는 O−E/V를 찾아보세요. log-rank p만으로는 통합 가능한 효과크기를 입력할 수 없습니다."],
    ["整群研究必须走设计效应路径，不能与未调整的臂级数据混池（有效样本量被高估）。","Cluster studies require design-effect adjustment. Pooling them with unadjusted arm-level data would overestimate the effective sample size.","Pour les études en grappes, appliquer obligatoirement la procédure d’ajustement pour l’effet du plan d’étude. Une combinaison avec des données par bras non ajustées surestimerait la taille effective de l’échantillon et n’est pas autorisée.","В кластерных исследованиях обязательно учитывайте дизайн-эффект. Не объединяйте эти оценки с нескорректированными данными по группам, иначе эффективный размер выборки будет завышен.","Los estudios por conglomerados deben seguir la vía del efecto de diseño. No los combine con datos por brazo sin ajustar, pues se sobreestimaría el tamaño muestral efectivo.","クラスター研究には必ずデザイン効果による調整を適用してください。有効標本サイズを過大評価するため、未調整の群別データとは一緒に統合できません。","Estudos por conglomerados devem seguir a via do efeito do desenho. Não os combine com dados por braço sem ajuste, pois isso superestimaria o tamanho efetivo da amostra.","Bei Clusterstudien ist die Adjustierung für den Designeffekt erforderlich. Gemeinsames Pooling mit unadjustierten Daten je Studienarm ist unzulässig, da es die effektive Stichprobengröße überschätzt.","У кластерским студијама обавезно узмите у обзир ефекат дизајна. Не обједињујте ове процене са некоригованим подацима по групама јер ће ефективна величина узорка бити прецењена.","군집 연구에는 반드시 설계 효과 보정 절차를 적용하세요. 유효 표본 크기가 과대평가되므로 보정하지 않은 군별 자료와 함께 통합할 수 없습니다."],
    ["含零格的研究走 zero_cell_binary 显式校正路径，其余研究保持原始计数路径；两者 measure 相同可混池，但 entry_method 会留在结果里供敏感性核查。","Use zero_cell_binary with an explicit correction for studies with zero cells. Retain raw counts for the others. They can be pooled if measure matches. Results retain entry_method for sensitivity checks.","Pour les études avec cellules nulles, choisir explicitement une correction dans zero_cell_binary. Conserver la méthode des effectifs bruts pour les autres études. Les deux méthodes peuvent être combinées si la valeur de measure est identique. Le champ entry_method reste dans les résultats pour les analyses de sensibilité.","Для исследований с нулевыми ячейками используйте zero_cell_binary и явно выберите поправку. Для остальных вводите исходные частоты. Если значение measure совпадает, результаты можно объединять. Поле entry_method сохраняется в результатах для анализа чувствительности.","Para estudios con celdas con cero, use la corrección explícita de zero_cell_binary. Para los demás, conserve la vía de los recuentos originales. Se pueden combinar si coincide el campo measure. Los resultados conservan entry_method para comprobar la sensibilidad.","度数が 0 のセルがある研究では zero_cell_binary で補正方法を明示し、それ以外の研究では元の度数をそのまま用います。measure が同じなら両者を一緒に統合できます。感度分析で確認できるよう、結果に entry_method が残ります。","Para estudos com células com zero, use a correção explícita de zero_cell_binary. Para os demais, mantenha a via das contagens originais. É possível combiná-los se o campo measure for igual. Os resultados mantêm entry_method para verificar a sensibilidade.","Bei Studien mit Nullzellen in zero_cell_binary ausdrücklich eine Korrektur auswählen. Für die übrigen Studien die ursprünglichen Häufigkeiten verwenden. Bei gleichem Wert von measure ist gemeinsames Pooling zulässig. Für Sensitivitätsprüfungen bleibt entry_method in den Ergebnissen erhalten.","За студије са ћелијама које садрже нулу користите zero_cell_binary и изричито изаберите корекцију. За остале студије унесите изворне учесталости. Ако је вредност поља measure иста, резултати се могу објединити. Поље entry_method остаје у резултатима ради анализе осетљивости.","빈도가 0인 셀이 있는 연구는 zero_cell_binary에서 보정 방법을 명시하고 나머지 연구는 원래 빈도를 그대로 사용합니다. measure가 같으면 함께 통합할 수 있습니다. 민감도 분석에서 확인할 수 있도록 결과에 entry_method가 남습니다."],
    ["标准差","Standard deviation","Écart-type","Стандартное отклонение","Desviación estándar","標準偏差","Desvio padrão","Standardabweichung","Стандардна девијација","표준편차"],
    ["样本标准差","Sample standard deviation","Écart-type de l’échantillon","Выборочное стандартное отклонение","Desviación estándar muestral","標本標準偏差","Desvio padrão amostral","Stichprobenstandardabweichung","Стандардна девијација узорка","표본 표준편차"],
  [
    "请核对 Bonett（2021）第 3 卷第 3.4 节、公式 3.11–3.12 及例 3.6/3.8；四分相关近似见 Bonett 与 Price（2005）。该近似使用校正后的优势比及依赖边际分布的指数，并非最大似然估计。请引用实际方法和研究报告；不要使用连续 Pearson 相关的标准误 1/√(n−3) 替代。",
    "Verify Bonett (2021), Volume 3, §3.4, equations 3.11–3.12 and examples 3.6/3.8; Bonett & Price (2005) for the tetrachoric approximation. The approximation uses a corrected odds ratio and a marginal-adaptive exponent, not maximum likelihood. Cite the chosen method and source report; review the original book text. Do not substitute the continuous-Pearson SE 1/√(n−3)."
  ],
  [
    "请核对 Harrer 等（2022）《Doing Meta-Analysis with R》第 4.2.2 节，第 112–114 页（Glass 段落在第 113 页），以及 Hedges（1982）。计算对应 metafor 的 SMD1、correct=FALSE、vtype=LS。请核对原文，并引用标准化方式、方差方法和研究报告。",
    "Check Harrer et al. (2022), Doing Meta-Analysis with R, §4.2.2, pp. 112–114 (Glass passage p. 113), and Hedges (1982). The calculation matches metafor SMD1, correct=FALSE, vtype=LS. Verify the original methods and cite the standardizer, variance method and study reports."
  ],
  [
    "请核对 Borenstein 等（2021）《Introduction to Meta-Analysis》第 2 版第 4 章，第 30–31 页，以及 Hedges、Gurevitch 与 Curtis（1999）公式 1。这里使用未校正的对数均值比及分组 delta 方差（metafor ROM、correct=FALSE、vtype=LS）。请引用方法和研究报告；原书印出的标准误与所印方差的平方根不一致。",
    "Verify Borenstein et al. (2021), Introduction to Meta-Analysis, 2nd ed., chapter 4, pp. 30–31, and Hedges, Gurevitch & Curtis (1999), equation 1. This uses uncorrected log ROM with separate-arm delta variances (metafor ROM, correct=FALSE, vtype=LS). Cite the method and source reports; the book's printed SE differs from the square root of its printed variance."
  ],
  [
    "原文报告的效应及不确定性，请核对",
    "For reported effects and uncertainty, check the"
  ],
  [
    "Cochrane Handbook 第 6 章，第 6.3.1–6.3.2 节",
    "Cochrane Handbook ch. 6, §§6.3.1–6.3.2",
    "Cochrane Handbook, ch. 6, §§6.3.1–6.3.2",
    "Cochrane Handbook, гл. 6, §§6.3.1–6.3.2",
    "Cochrane Handbook, cap. 6, §§6.3.1–6.3.2",
    "Cochrane Handbook 第6章、§§6.3.1–6.3.2",
    "Cochrane Handbook, cap. 6, §§6.3.1–6.3.2",
    "Cochrane Handbook, Kap. 6, §§6.3.1–6.3.2",
    "Cochrane Handbook, погл. 6, §§6.3.1–6.3.2",
    "Cochrane Handbook 제6장, §§6.3.1–6.3.2"
  ],
  [
    "。比值效应在对数尺度上分析。请引用实际计算方法和研究报告；发表前核对检验及区间假设。",
    ". Ratio effects are analysed on the log scale. Cite the actual calculation and study report; verify the test and interval assumptions against the original methods before publication."
  ],
  [
    "将 log-rank 的 O−E 与 V 换算为效应时，请核对",
    "For log-rank O−E and V conversion, check"
  ],
  [
    "Tierney 等（2007）公式 7",
    "Tierney et al. (2007), equation 7",
    "Tierney et al. (2007), équation 7",
    "Tierney et al. (2007), уравнение 7",
    "Tierney et al. (2007), ecuación 7",
    "Tierney et al. (2007)、式 7",
    "Tierney et al. (2007), equação 7",
    "Tierney et al. (2007), Gleichung 7",
    "Tierney et al. (2007), једначина 7",
    "Tierney et al. (2007), 식 7"
  ],
  [
    "Cochrane Handbook 第 6 章，第 6.8.2 节",
    "Cochrane Handbook ch. 6, §6.8.2",
    "Cochrane Handbook, ch. 6, §6.8.2",
    "Cochrane Handbook, гл. 6, §6.8.2",
    "Cochrane Handbook, cap. 6, §6.8.2",
    "Cochrane Handbook 第6章、§6.8.2",
    "Cochrane Handbook, cap. 6, §6.8.2",
    "Cochrane Handbook, Kap. 6, §6.8.2",
    "Cochrane Handbook, погл. 6, §6.8.2",
    "Cochrane Handbook 제6장, §6.8.2"
  ],
  [
    "。请核对治疗组符号、事件定义和原始方法，并引用换算方法和研究报告。",
    ". Verify the treatment-arm sign, event definition and original methods before publication, and cite the conversion method and study report."
  ],
  [
    "配对与变化值数据格式，请核对 Borenstein 等（2021）",
    "For paired and change-score formats, check Borenstein et al. (2021),"
  ],
  [
    "，第 2 版第 4 章，第 23–29 页；Cooper、Hedges 与 Valentine 主编（2019）",
    ", 2nd ed., ch. 4, pp. 23–29; Cooper, Hedges & Valentine (eds., 2019),",
    ", 2e éd., ch. 4, p. 23–29 ; Cooper, Hedges & Valentine (dir., 2019),",
    ", 2-е изд., гл. 4, с. 23–29; Cooper, Hedges & Valentine (ред., 2019),",
    ", 2.ª ed., cap. 4, pp. 23–29; Cooper, Hedges & Valentine (eds., 2019),",
    "、第2版第4章pp.23–29；Cooper, Hedges & Valentine（eds., 2019）,",
    ", 2.ª ed., cap. 4, pp. 23–29; Cooper, Hedges & Valentine (eds., 2019),",
    ", 2. Aufl., Kap. 4, S. 23–29; Cooper, Hedges & Valentine (Hrsg., 2019),",
    ", 2. изд., погл. 4, стр. 23–29; Cooper, Hedges & Valentine (ур., 2019),",
    ", 제2판 제4장 pp.23–29; Cooper, Hedges & Valentine (eds., 2019),"
  ],
  [
    "，第 11 章，第 211–216 页；以及 Cochrane Handbook 第 6 章和第 23 章。请引用实际使用的方法、假定相关系数的来源及研究报告；撰写前核对原书和设计假设。",
    ", ch. 11, pp. 211–216; and Cochrane Handbook ch. 6 and 23. Cite the method actually used, the source of any assumed correlation, and the study report. Verify the book text and design assumptions before writing."
  ],
  [
    "独立两组 t、精确 p 值、两组 F 或 Cohen d 换算，请核对 Borenstein 等（2021）",
    "For independent-group t, exact p, two-group F or Cohen d conversion, check Borenstein et al. (2021),"
  ],
  [
    "，第 2 版第 4 章，第 24、26–28 页，以及",
    ", 2nd ed., ch. 4, pp. 24 and 26–28, and the",
    ", 2e éd., ch. 4, p. 24 et 26–28, et le",
    ", 2-е изд., гл. 4, с. 24 и 26–28, а также",
    ", 2.ª ed., cap. 4, pp. 24 y 26–28, y el",
    "、第2版第4章pp.24、26–28、および",
    ", 2.ª ed., cap. 4, pp. 24 e 26–28, e o",
    ", 2. Aufl., Kap. 4, S. 24 und 26–28, und die",
    ", 2. изд., погл. 4, стр. 24 и 26–28, и",
    ", 제2판 제4장 pp.24 및 26–28, 그리고 "
  ],
  [
    "metafor escalc 的 SMD 文档", "metafor escalc SMD documentation", "Documentation de metafor::escalc pour le SMD", "Документация metafor::escalc для SMD", "Documentación de metafor::escalc para SMD", "metafor escalc SMD documentation", "Documentação de metafor::escalc para SMD", "SMD-Dokumentation zu metafor::escalc", "Документација metafor::escalc за SMD", "metafor escalc SMD documentation"
  ],
  [
    "。请引用换算方法和原始研究报告；发表前核对原书、检验设计和效应方向。",
    ". Cite the conversion method and original study report; verify the book text, test design and effect direction before publication."
  ],
  [
    "单组均值与比例输入，请核对 Harrer 等（2022）",
    "For one-group mean and proportion inputs, check Harrer et al. (2022),"
  ],
  [
    "，第 3.2.1–3.2.2 节（59–61 页）及第 4.2.6 节（132–134 页）。由原文区间换算标准误，请核对",
    ", §§3.2.1–3.2.2 (pp. 59–61) and §4.2.6 (pp. 132–134). For reported CI to SE conversion, check"
  ],
  [
    "。单组发生率，请核对",
    ". For one-group rates, check"
  ],
  [
    "metafor escalc 文档", "metafor escalc documentation", "Documentation de metafor::escalc", "Документация metafor::escalc", "Documentación de metafor::escalc", "metafor escalc documentation", "Documentação de metafor::escalc", "Dokumentation zu metafor::escalc", "Документација metafor::escalc", "metafor escalc documentation"
  ],
  [
    "；计数似然模型，请核对",
    "; for count likelihood models, check"
  ],
  [
    "metafor rma.glmm 文档", "metafor rma.glmm documentation", "Documentation de metafor::rma.glmm", "Документация metafor::rma.glmm", "Documentación de metafor::rma.glmm", "metafor rma.glmm documentation", "Documentação de metafor::rma.glmm", "Dokumentation zu metafor::rma.glmm", "Документација metafor::rma.glmm", "metafor rma.glmm documentation"
  ],
  [
    "。这些格式使用正态逆方差近似；区间及原始尺度精度换算为近似方法，变换后的比例与发生率输入不接受边界值。请引用实际计算方法、研究报告及模型，并核对原文。",
    ". These formats use normal inverse-variance approximations; direct CI and raw-scale precision conversions are approximate, and transformed proportion/rate inputs reject boundary values. Cite the actual calculation, study reports and any model used, and verify the original book or method text before publication."
  ],
  [
    "Cochrane Handbook 第 23 章，第 23.1.4–23.1.5 节",
    "Cochrane Handbook ch. 23, §§23.1.4–23.1.5",
    "Cochrane Handbook, ch. 23, §§23.1.4–23.1.5",
    "Cochrane Handbook, гл. 23, §§23.1.4–23.1.5",
    "Cochrane Handbook, cap. 23, §§23.1.4–23.1.5",
    "Cochrane Handbook 第23章、§§23.1.4–23.1.5",
    "Cochrane Handbook, cap. 23, §§23.1.4–23.1.5",
    "Cochrane Handbook, Kap. 23, §§23.1.4–23.1.5",
    "Cochrane Handbook, погл. 23, §§23.1.4–23.1.5",
    "Cochrane Handbook 제23장, §§23.1.4–23.1.5"
  ],
  [
    "Cochrane Handbook 第 23.3.4 节",
    "Cochrane Handbook §23.3.4",
    "Cochrane Handbook, §23.3.4",
    "Cochrane Handbook, §23.3.4",
    "Cochrane Handbook, §23.3.4",
    "Cochrane Handbook §23.3.4",
    "Cochrane Handbook, §23.3.4",
    "Cochrane Handbook, §23.3.4",
    "Cochrane Handbook, §23.3.4",
    "Cochrane Handbook §23.3.4"
  ],
  [
    "Cochrane Handbook 第 10.14 节；Harrer 等（2022）",
    "Cochrane Handbook §10.14; Harrer et al. (2022),",
    "Cochrane Handbook, §10.14 ; Harrer et al. (2022),",
    "Cochrane Handbook, §10.14; Harrer et al. (2022),",
    "Cochrane Handbook, §10.14; Harrer et al. (2022),",
    "Cochrane Handbook §10.14；Harrer et al. (2022),",
    "Cochrane Handbook, §10.14; Harrer et al. (2022),",
    "Cochrane Handbook, §10.14; Harrer et al. (2022),",
    "Cochrane Handbook, §10.14; Harrer et al. (2022),",
    "Cochrane Handbook §10.14; Harrer et al. (2022),"
  ],
  [
    "，第 11–12 章及第 17 章。",
    ", chs. 11–12 and 17.",
    ", ch. 11–12 et 17.",
    ", гл. 11–12 и 17.",
    ", caps. 11–12 y 17.",
    "、第11–12章および第17章。",
    ", caps. 11–12 e 17.",
    ", Kap. 11–12 und 17.",
    ", погл. 11–12 и 17.",
    ", 제11–12장 및 제17장."
  ],
  [
    "RR、OR、HR 和发生率比要求正的估计值及对数尺度标准误。FISHER_Z 保存 Fisher z，合并后显示相关系数 r。MEAN 使用结局原始单位；LOGIT_PROP 和 LOG_RATE 保存 logit 或对数估计及标准误，再显示比例或发生率。单组分析请在比较组中明确标注，并核对单位、人群与时间点的可比性。",
    "RR/OR/HR/rate ratio require a positive estimate and log-scale SE. FISHER_Z stores Fisher's z and reports pooled correlation r. MEAN uses the outcome unit; LOGIT_PROP and LOG_RATE store logit/log estimates and their SE, then display pooled proportions/rates. Use a one-group label in Comparison and keep units, populations and time points comparable."
  ],
  [
    "研究影响诊断逐研究删除并重新拟合所选模型。请核对 Viechtbauer 与 Cheung（2010），DOI 10.1002/jrsm.11，以及 Harrer 等（2022）",
    "Study influence uses whole-study deletion and refits the selected model. Check Viechtbauer & Cheung (2010), DOI 10.1002/jrsm.11, and Harrer et al. (2022),"
  ],
  [
    "，第 5.4.2 节，第 156–162 页。诊断值较大并不自动构成排除研究的理由；发表前请核对方法和原始报告。",
    ", §5.4.2, pp. 156–162. A large diagnostic does not automatically justify excluding a study; verify method and source reports before publication."
  ],
  [
    "，第 4.2.1/4.4.5、12.2.2、3.7.6 及 4.8.5 节。尚未核实该书是否明确给出了 μ 的 Student-t 先验。",
    ", §§4.2.1/4.4.5, 12.2.2, 3.7.6 and 4.8.5. The book's explicit Student-t prior on μ has not been verified."
  ],
  [
    "，第 4.1 章及第 4.2.1、4.2.3、4.4.4 节（本地 PDF 第 214–215、224–225、228–232、251–253 页）。",
    ", ch. 4.1 and §§4.2.1, 4.2.3, 4.4.4 (local PDF pp. 214–215, 224–225, 228–232, 251–253).",
    ", ch. 4.1 et §§4.2.1, 4.2.3, 4.4.4 (PDF local p. 214–215, 224–225, 228–232, 251–253).",
    ", гл. 4.1 и §§4.2.1, 4.2.3, 4.4.4 (локальный PDF, с. 214–215, 224–225, 228–232, 251–253).",
    ", cap. 4.1 y §§4.2.1, 4.2.3, 4.4.4 (PDF local, pp. 214–215, 224–225, 228–232, 251–253).",
    "、第4.1章および§§4.2.1、4.2.3、4.4.4（ローカルPDF pp.214–215、224–225、228–232、251–253）。",
    ", cap. 4.1 e §§4.2.1, 4.2.3, 4.4.4 (PDF local, pp. 214–215, 224–225, 228–232, 251–253).",
    ", Kap. 4.1 und §§4.2.1, 4.2.3, 4.4.4 (lokales PDF, S. 214–215, 224–225, 228–232, 251–253).",
    ", погл. 4.1 и §§4.2.1, 4.2.3, 4.4.4 (локални PDF, стр. 214–215, 224–225, 228–232, 251–253).",
    ", 제4.1장 및 §§4.2.1, 4.2.3, 4.4.4(로컬 PDF pp.214–215, 224–225, 228–232, 251–253)."
  ],
  [
    "基础效应量与逆方差合并：Harrer 等（2022）",
    "Core effect sizes and inverse-variance synthesis: Harrer et al. (2022),"
  ],
  [
    "，第 2 版第 11–14 章及第 17 章。SMD 须核对已保存的标准化方式：Hedges g 使用合并标准差及小样本校正（Hedges，1981，DOI 10.3102/10769986006002107）；Glass Δ 使用对照组标准差（Harrer 等，第 4.2.2 节，112–114 页）。随机效应方差估计请引用实际采用的方法：DerSimonian 与 Laird（1986），DOI 10.1016/0197-2456(86)90046-2；Paule 与 Mandel（1982）",
    ", 2nd ed., ch. 11–14, 17. For SMD, check the saved standardizer: Hedges g uses pooled SD and a small-sample correction (Hedges 1981, DOI 10.3102/10769986006002107); Glass Δ uses the control-arm SD (Harrer et al., §4.2.2, pp. 112–114). Cite the selected random-effects estimator: DerSimonian & Laird (1986), DOI 10.1016/0197-2456(86)90046-2; Paule & Mandel (1982),"
  ],
  [
    "87:377–385；或 REML，见 Harrer 等第 4.1.2.1 节，102–103 页、",
    "87:377–385; or REML as described by Harrer et al., §4.1.2.1, pp. 102–103,"
  ],
  [
    "以及 Cochrane Handbook 第 10 章。修正 HKSJ 见 Harrer 第 4 章及 Knapp 与 Hartung（2003），DOI 10.1002/sim.1482。预测区间采用 Borenstein 第 17 章的 k−2 自由度约定。请核对原文，并仅引用实际使用的方法。",
    ", and the Cochrane Handbook, ch. 10. For modified HKSJ, see Harrer ch. 4 and Knapp & Hartung (2003), DOI 10.1002/sim.1482. The prediction interval uses Borenstein ch. 17's k−2 degrees of freedom convention. Check the original texts and cite the methods actually used."
  ],
  [
    "MD 使用各组自身的方差。将已报告区间换算为标准误，假定其在分析尺度上为对称正态区间。请核对参考书和适用条件；引用来源不代表数值与其他软件逐项一致。",
    "MD uses arm-specific variances. Converting a reported CI to SE assumes a symmetric normal interval on the analysis scale. Check the cited books and applicability; a citation does not establish numerical parity with other software."
  ],
  [
    "固定效应 GLS 不估计研究间异质性。2–8 个结局的 REML 估计研究间方差及相关；三个及以上结局要求每对结局至少有三项重叠研究，并拒绝奇异边界拟合。5–8 个结局需要更多计算及足够研究来稳定估计协方差。协方差与 SE² 必须使用相同的分析尺度。",
    "Fixed-effect GLS does not estimate between-study heterogeneity. Two- to eight-outcome REML estimates between-study variances and correlations; three or more outcomes need at least three overlapping studies per outcome pair and reject singular boundary fits. Five to eight outcomes require more computation and sufficient studies for stable covariance estimates. Covariance and SE² use the same analysis scale."
  ],
  [
    "此操作同时运行两个模型。共同概率或发生率模型假定各研究共享同一参数，并使用精确区间；随机截距模型允许 logit 或对数尺度上的研究间差异，使用近似 Wald 区间。运行前请确定报告哪个模型。",
    "This runs both models. The common probability or rate model assumes one value across studies and uses an exact interval. The random-intercept model allows between-study variation on the logit or log scale and uses an approximate Wald interval. Decide which result to report before running."
  ],
  [
    "查看单研究区间：比例、发生率、风险差或发生率比",
    "View study intervals: proportion, rate, risk difference or rate ratio"
  ],
  [
    "使用上方比较组、结局和时间点下已选的原始比例计数。至少需要三项非边界研究，少于十项时应谨慎。此单组比例变体不支持双臂 OR 或发生率。零事件及全事件研究的回归权重为零，并列为排除；不作连续性校正。",
    "Uses selected raw proportion counts from the comparison, outcome and time point above. At least three non-boundary studies are required; fewer than ten warrants caution. This single-proportion variant does not support two-arm OR or incidence rates. Zero-event and all-event studies have zero regression weight and are listed as excluded; no continuity correction is applied."
  ],
  [
    "运行 Peters 单组比例检验",
    "Run Peters single-proportion test"
  ],
  [
    "方法来源：Peters 等（2006），JAMA 295(6):676–680，DOI 10.1001/jama.295.6.676。单组比例扩展遵循 R meta 8.5-0 对 metaprop 对象的 metabias 实现。请核对原文与软件文档，引用实际使用的方法和变体；不对称不能确证发表偏倚。",
    "Method source: Peters et al. (2006), JAMA 295(6):676–680, DOI 10.1001/jama.295.6.676. The single-proportion extension follows R meta 8.5-0 metabias for metaprop objects. Verify the original paper and software documentation, and cite the method and variant used. Asymmetry cannot establish publication bias."
  ],
  [
    "，第 3.2.2、4.2.6 节，第 60–61、132–134 页（logit 比例与二项 logit 广义线性混合模型）；Borenstein 等（2021）",
    ", §§3.2.2, 4.2.6, pp. 60–61, 132–134 (logit proportions and binomial-logit GLMM); Borenstein et al. (2021),",
    ", §§3.2.2, 4.2.6, p. 60–61, 132–134 (proportions logit et GLMM logit binomiale) ; Borenstein et al. (2021),",
    ", §§3.2.2, 4.2.6, с. 60–61, 132–134 (logit-пропорции и биномиальный logit-GLMM); Borenstein et al. (2021),",
    ", §§3.2.2, 4.2.6, pp. 60–61, 132–134 (proporciones logit y GLMM logit binomial); Borenstein et al. (2021),",
    "、§§3.2.2、4.2.6、pp.60–61、132–134（logit 比例と二項 logit GLMM）；Borenstein et al. (2021),",
    ", §§3.2.2, 4.2.6, pp. 60–61, 132–134 (proporções logit e GLMM logit binomial); Borenstein et al. (2021),",
    ", §§3.2.2, 4.2.6, S. 60–61, 132–134 (Logit-Anteile und binomiale Logit-GLMM); Borenstein et al. (2021),",
    ", §§3.2.2, 4.2.6, стр. 60–61, 132–134 (logit пропорције и биномијални logit GLMM); Borenstein et al. (2021),",
    ", §§3.2.2, 4.2.6, pp.60–61, 132–134(logit 비율과 이항 logit GLMM); Borenstein et al. (2021),"
  ],
  [
    "，第 2 版第 50 章，第 465–468 页（患病率示例）；",
    ", 2nd ed., ch. 50, pp. 465–468 (prevalence example);",
    ", 2e éd., ch. 50, p. 465–468 (exemple de prévalence) ;",
    ", 2-е изд., гл. 50, с. 465–468 (пример по распространённости);",
    ", 2.ª ed., cap. 50, pp. 465–468 (ejemplo de prevalencia);",
    "、第2版第50章pp.465–468（有病率の例）；",
    ", 2.ª ed., cap. 50, pp. 465–468 (exemplo de prevalência);",
    ", 2. Aufl., Kap. 50, S. 465–468 (Beispiel zur Prävalenz);",
    ", 2. изд., погл. 50, стр. 465–468 (пример преваленције);",
    ", 제2판 제50장 pp.465–468(유병률 예시);"
  ],
  [
    "metafor rma.glmm 方法文档", "metafor rma.glmm methods", "Documentation méthodologique de metafor::rma.glmm", "Описание метода metafor::rma.glmm", "Documentación metodológica de metafor::rma.glmm", "metafor rma.glmm methods", "Documentação metodológica de metafor::rma.glmm", "Methodendokumentation zu metafor::rma.glmm", "Опис методе metafor::rma.glmm", "metafor rma.glmm methods"
  ],
  [
    "提供二项与泊松计数似然方法。请引用实际模型及各研究报告；核对原始方法、人群、事件定义和人时单位是否可比。",
    "for binomial and Poisson count likelihoods. Cite the actual model and every source report; check the original method text and whether study populations, event definitions, and person-time units are comparable."
  ],
  [
    "共同概率／发生率分支使用精确区间：Clopper 与 Pearson（1934），DOI 10.1093/biomet/26.4.404；Garwood（1936），DOI 10.1093/biomet/28.3-4.437。随机截距分支在可识别时报告条件性参考组估计及基于观察信息的 Wald 区间；边际均值另行标注。请结合异质性、研究数较少及边界拟合解释。",
    "The common-probability/rate branch uses exact intervals: Clopper & Pearson (1934), DOI 10.1093/biomet/26.4.404; Garwood (1936), DOI 10.1093/biomet/28.3-4.437. The random-intercept branch reports a conditional reference-group estimate and an observed-information Wald interval when identifiable; its marginal mean is separately labeled. Heterogeneity, small study counts and boundary fits require interpretation."
  ],
  [
    "，第 2 版第 42 章，第 369–376 页（MH OR、Peto）；Harrer 等（2022）",
    ", 2nd ed., ch. 42, pp. 369–376 (MH OR, Peto); Harrer et al. (2022),",
    ", 2e éd., ch. 42, p. 369–376 (MH OR, Peto) ; Harrer et al. (2022),",
    ", 2-е изд., гл. 42, с. 369–376 (MH OR, Peto); Harrer et al. (2022),",
    ", 2.ª ed., cap. 42, pp. 369–376 (MH OR, Peto); Harrer et al. (2022),",
    "、第2版第42章pp.369–376（MH OR、Peto）；Harrer et al. (2022),",
    ", 2.ª ed., cap. 42, pp. 369–376 (MH OR, Peto); Harrer et al. (2022),",
    ", 2. Aufl., Kap. 42, S. 369–376 (MH OR, Peto); Harrer et al. (2022),",
    ", 2. изд., погл. 42, стр. 369–376 (MH OR, Peto); Harrer et al. (2022),",
    ", 제2판 제42장 pp.369–376(MH OR, Peto); Harrer et al. (2022),"
  ],
  [
    "，第 4 章，第 115–119 页。Mantel 与 Haenszel（1959），DOI 10.1093/jnci/22.4.719。RR/RD 公式见 Cochrane RevMan 5 统计算法。",
    ", ch. 4, pp. 115–119. Mantel & Haenszel (1959), DOI 10.1093/jnci/22.4.719. RR/RD formulas: Cochrane RevMan 5 statistical algorithms.",
    ", ch. 4, p. 115–119. Mantel & Haenszel (1959), DOI 10.1093/jnci/22.4.719. Formules RR/RD : algorithmes statistiques de Cochrane RevMan 5.",
    ", гл. 4, с. 115–119. Mantel & Haenszel (1959), DOI 10.1093/jnci/22.4.719. Формулы RR/RD: статистические алгоритмы Cochrane RevMan 5.",
    ", cap. 4, pp. 115–119. Mantel & Haenszel (1959), DOI 10.1093/jnci/22.4.719. Fórmulas RR/RD: algoritmos estadísticos de Cochrane RevMan 5.",
    "、第4章pp.115–119。Mantel & Haenszel (1959)、DOI 10.1093/jnci/22.4.719。RR/RD の式は Cochrane RevMan 5 の統計アルゴリズムを参照。",
    ", cap. 4, pp. 115–119. Mantel & Haenszel (1959), DOI 10.1093/jnci/22.4.719. Fórmulas RR/RD: algoritmos estatísticos do Cochrane RevMan 5.",
    ", Kap. 4, S. 115–119. Mantel & Haenszel (1959), DOI 10.1093/jnci/22.4.719. RR/RD-Formeln: statistische Algorithmen von Cochrane RevMan 5.",
    ", погл. 4, стр. 115–119. Mantel & Haenszel (1959), DOI 10.1093/jnci/22.4.719. Формуле RR/RD: статистички алгоритми Cochrane RevMan 5.",
    ", 제4장 pp.115–119. Mantel & Haenszel (1959), DOI 10.1093/jnci/22.4.719. RR/RD 공식: Cochrane RevMan 5 통계 알고리즘."
  ],
  [
    "配对观测请使用",
    "For matched observations, use the"
  ],
  [
    "配对表区间查看器",
    "paired table interval viewer"
  ],
  [
    "输入一项研究的计数。自然尺度区间用于描述该研究，并非合并治疗效应；不能反推标准误后用于逆方差合并。",
    "Enter counts from one study. These natural-scale intervals describe that study; they are not pooled treatment effects and must not be converted into an SE for inverse-variance pooling."
  ],
  [
    "比例（事件数／人数）",
    "Proportion (events / people)"
  ],
  [
    "发生率（事件数／人时）",
    "Rate (events / person-time)"
  ],
  [
    "风险差（独立组）",
    "Risk difference (independent groups)"
  ],
  [
    "发生率比（独立泊松计数）",
    "Rate ratio (independent Poisson counts)"
  ],
  [
    "请先选择统计量",
    "Choose quantity first"
  ],
  [
    "人数或人时",
    "People or person-time"
  ],
  ["对照组总人数", "Control total people", "Effectif total du groupe témoin", "Всего участников в контрольной группе", "Total del grupo control", "対照群の総人数", "Total do grupo controle", "Gesamtzahl der Kontrollgruppe", "Укупно у контролној групи", "대조군 전체 인원"],
  [
    "仅用于独立组。方向为治疗组风险减去对照组风险；正值表示治疗组事件更多，不一定有益。Newcombe 方法 10 使用未作连续性校正的 Wilson 界限，属于近似而非精确区间。接近零事件或全事件时 Wald 可能低估不确定性；两组方差均为零时拒绝计算。",
    "Independent groups only. Direction is treatment risk minus control risk; a positive value means more events under treatment, not necessarily benefit. Newcombe method 10 uses Wilson limits without continuity correction; it is an approximation, not an exact interval. Wald can understate uncertainty near zero or all events and is rejected when both arm variances are zero."
  ],
  [
    "用于独立泊松计数，两组须使用相同人时单位。发生率比 =（治疗组事件数／治疗组人时）÷（对照组事件数／对照组人时）。精确区间偏保守；中 P 区间覆盖率可能低于标称水平。单组零事件可产生 0 或 ∞；两组均零事件不提供发生率比信息，拒绝计算。JSON 中无限界限记录为 \"Infinity\" 或 \"-Infinity\"，而不是缺失值。",
    "Independent Poisson counts; use the same person-time unit for both arms. IRR = (treatment events / treatment person-time) ÷ (control events / control person-time). Exact intervals are conservative; mid-P intervals can have coverage below the nominal level. A single zero-event arm can produce 0 or ∞; two zero-event arms provide no rate-ratio information and are rejected. JSON records encode infinite bounds as \"Infinity\" or \"-Infinity\", never as missing values."
  ],
  [
    "研究报告及页码／表格（写入导出记录）",
    "Study report and page / table (for the exported record)"
  ],
  [
    "需要保守覆盖率时，可考虑 Clopper–Pearson（比例）或 Garwood（发生率）。Wilson、中 P 和 Byar 的覆盖率可能低于标称水平。Jeffreys 报告未修正的贝叶斯等尾可信区间，其边界不必包含 0 或 1。",
    "For conservative coverage, consider Clopper–Pearson (proportions) or Garwood (rates). Wilson, mid-P and Byar can have coverage below the nominal level. Jeffreys reports an unmodified Bayesian equal-tailed credible interval; its boundary limits need not contain 0 or 1."
  ],
  [
    "计算单研究区间",
    "Calculate study interval"
  ],
  [
    "导出区间记录（JSON）",
    "Export interval record (JSON)"
  ],
  [
    "方法来源随结果及导出记录提供。发表时请核对原始论文或书籍，并引用实际使用的方法和研究报告。此查看器不会向合并分析数据集保存效应量。",
    "Method sources appear with the result and export. Check the original paper or book, and cite the method actually used plus the study report when publishing. This viewer does not save an effect to the synthesis dataset."
  ],
  [
    "漏斗图与 Egger 选项请参见 Harrer 等（2022）",
    "For funnel-plot and Egger options: Harrer et al. (2022),"
  ],
  [
    "，第 9 章，第 242–244 页；Egger 等（1997），DOI 10.1136/bmj.315.7109.629。请引用实际使用的方法。",
    ", ch. 9, pp. 242–244; Egger et al. (1997), DOI 10.1136/bmj.315.7109.629. Cite the method actually used."
  ],
  [
    "，第 2 版第 22 章。Knapp 与 Hartung（2003），DOI 10.1002/sim.1482。",
    ", 2nd ed., ch. 22. Knapp & Hartung (2003), DOI 10.1002/sim.1482.",
    ", 2e éd., ch. 22. Knapp & Hartung (2003), DOI 10.1002/sim.1482.",
    ", 2-е изд., гл. 22. Knapp & Hartung (2003), DOI 10.1002/sim.1482.",
    ", 2.ª ed., cap. 22. Knapp & Hartung (2003), DOI 10.1002/sim.1482.",
    "、第2版第22章。Knapp & Hartung (2003)、DOI 10.1002/sim.1482。",
    ", 2.ª ed., cap. 22. Knapp & Hartung (2003), DOI 10.1002/sim.1482.",
    ", 2. Aufl., Kap. 22. Knapp & Hartung (2003), DOI 10.1002/sim.1482.",
    ", 2. изд., погл. 22. Knapp & Hartung (2003), DOI 10.1002/sim.1482.",
    ", 제2판 제22장. Knapp & Hartung (2003), DOI 10.1002/sim.1482."
  ],
  [
    "，第 9 章，第 242–244 页。原始方法：Begg 与 Mazumdar（1994），DOI 10.2307/2533446；Rosenthal（1979），DOI 10.1037/0033-2909.86.3.638；Orwin（1983），DOI 10.3102/10769986008002157；Duval 与 Tweedie（2000），DOI 10.1111/j.0006-341X.2000.00455.x。仅引用实际使用的方法。剪补法属于敏感性分析。",
    ", ch. 9, pp. 242–244. Original methods: Begg & Mazumdar (1994), DOI 10.2307/2533446; Rosenthal (1979), DOI 10.1037/0033-2909.86.3.638; Orwin (1983), DOI 10.3102/10769986008002157; Duval & Tweedie (2000), DOI 10.1111/j.0006-341X.2000.00455.x. Cite only methods actually used. Trim-and-fill is a sensitivity analysis."
  ],
  [
    "Cochrane Handbook 第 11 章，第 11.4.3 节；Harrer 等（2022）",
    "Cochrane Handbook, Chapter 11, §11.4.3; Harrer et al. (2022),",
    "Cochrane Handbook, ch. 11, §11.4.3 ; Harrer et al. (2022),",
    "Cochrane Handbook, гл. 11, §11.4.3; Harrer et al. (2022),",
    "Cochrane Handbook, cap. 11, §11.4.3; Harrer et al. (2022),",
    "Cochrane Handbook 第11章§11.4.3；Harrer et al. (2022),",
    "Cochrane Handbook, cap. 11, §11.4.3; Harrer et al. (2022),",
    "Cochrane Handbook, Kap. 11, §11.4.3; Harrer et al. (2022),",
    "Cochrane Handbook, погл. 11, §11.4.3; Harrer et al. (2022),",
    "Cochrane Handbook 제11장 §11.4.3; Harrer et al. (2022),"
  ],
  [
    "，第 12 章，第 12.2.1 节，第 336–338 页（对比网络模型及随机效应扩展），342–344 页（设计间 Q）；Hedges（2019），载于",
    ", ch. 12, §12.2.1, pp. 336–338 (contrast network model and random-effects extension), pp. 342–344 (between-design Q); Hedges (2019), in",
    ", ch. 12, §12.2.1, p. 336–338 (modèle de réseau par contrastes et extension à effets aléatoires), p. 342–344 (Q entre designs) ; Hedges (2019), dans",
    ", гл. 12, §12.2.1, с. 336–338 (модель сетевого контраста и расширение случайных эффектов), с. 342–344 (Q между дизайнами); Hedges (2019), в",
    ", cap. 12, §12.2.1, pp. 336–338 (modelo de red por contrastes y extensión de efectos aleatorios), pp. 342–344 (Q entre diseños); Hedges (2019), en",
    "、第12章§12.2.1、pp.336–338（対比ネットワークモデルとランダム効果拡張）、pp.342–344（デザイン間Q）；Hedges (2019) 所収：",
    ", cap. 12, §12.2.1, pp. 336–338 (modelo de rede por contrastes e extensão de efeitos aleatórios), pp. 342–344 (Q entre delineamentos); Hedges (2019), em",
    ", Kap. 12, §12.2.1, S. 336–338 (Kontrast-Netzwerkmodell und Random-Erweiterung), S. 342–344 (Q zwischen Designs); Hedges (2019), in",
    ", погл. 12, §12.2.1, стр. 336–338 (модел мреже контраста и проширење случајних ефеката), стр. 342–344 (Q између дизајна); Hedges (2019), у",
    ", 제12장 §12.2.1, pp.336–338(대비 네트워크 모형과 임의효과 확장), pp.342–344(설계 간 Q); Hedges (2019),"
  ],
  [
    "，第 13 章，第 13.1.1 节，第 282–283 页（相依比较）。协方差感知路径需要提供研究内协方差。REML 假定各组偏差独立、方差相同，且共享一个 τ²。独立的设计间 Q 检验仅采用固定效应；两种分析均不检验可传递性。请核对原书、模型假设和研究报告，并引用实际方法。",
    ", ch. 13, §13.1.1, pp. 282–283 (dependent comparisons). The covariance-aware path requires supplied within-study covariance. REML assumes independent equal-variance arm deviations and one common τ². The separate between-design Q test is fixed-effect only; neither analysis checks transitivity. Verify the book text, model assumptions and source reports; cite the methods actually used."
  ],
  [
    "直接／间接对比分解会从间接网络中排除整项直接研究的数据块。随机效应为两个部分分别估计 REML τ²，不同于 netmeta 的共同网络 τ² 约定。请核对 Harrer 等（2022）第 12 章，352–353 页，以及 Dias 等（2010），DOI 10.1002/sim.3767，并引用方法和研究报告。不一致性 p 值不能评估可传递性；请检查效应修饰变量。",
    "The direct/indirect contrast split excludes entire direct-study blocks from the indirect network. Random effects estimates separate REML τ² values for each partition, unlike netmeta's common network τ² convention. Check Harrer et al. (2022), ch. 12, pp. 352–353, and Dias et al. (2010), DOI 10.1002/sim.3767. Verify the original sources and cite the method and study reports. A disagreement p-value does not assess transitivity; check effect modifiers."
  ],
  [
    "，第 4.1.2.1–2 节，第 102–104 页（方差估计与 HKSJ 区间）。",
    ", §§4.1.2.1–2, pp. 102–104 (variance estimators and HKSJ intervals).",
    ", §§4.1.2.1–2, p. 102–104 (estimateurs de variance et intervalles HKSJ).",
    ", §§4.1.2.1–2, с. 102–104 (оценки дисперсии и интервалы HKSJ).",
    ", §§4.1.2.1–2, pp. 102–104 (estimadores de varianza e intervalos HKSJ).",
    "、§§4.1.2.1–2、pp.102–104（分散推定量と HKSJ 区間）。",
    ", §§4.1.2.1–2, pp. 102–104 (estimadores de variância e intervalos HKSJ).",
    ", §§4.1.2.1–2, S. 102–104 (Varianzschätzer und HKSJ-Intervalle).",
    ", §§4.1.2.1–2, стр. 102–104 (процене варијансе и HKSJ интервали).",
    ", §§4.1.2.1–2, pp.102–104(분산 추정량과 HKSJ 구간)."
  ],
  [
    "相关线性剂量趋势的 GLS 见 Greenland 与 Longnecker（1992），DOI 10.1093/oxfordjournals.aje.a116237。Cooper 等（2019）",
    "For GLS of correlated linear dose trends, see Greenland & Longnecker (1992), DOI 10.1093/oxfordjournals.aje.a116237. Cooper et al. (2019),"
  ],
  [
    "，第 3 版第 13 章，第 282–284 页讨论研究内相依效应；Grant 与 Di Tanna（2025）",
    ", 3rd ed., ch. 13, pp. 282–284 discusses dependent effects within studies; Grant & Di Tanna (2025),"
  ],
  [
    "，第 17.1 节仅提供剂量分析背景。本模块需要正确尺度上的协方差矩阵，并拟合两阶段线性斜率；这些书籍并未校准这一确切组合。",
    ", §17.1 provides dose-analysis background only. This module requires a covariance matrix on the correct scale and fits a two-stage linear slope; the books do not calibrate this exact combination."
  ],
  [
    "Borenstein 等（2021）《Introduction to Meta-Analysis》第 2 版第 39 章，第 351–355 页提供个体参与者数据的概念指导。请核对原文，并引用实际计算方法和研究报告。",
    "Borenstein et al. (2021), Introduction to Meta-Analysis, 2nd ed., Chapter 39, pp. 351–355 provides conceptual IPD guidance. Check the original text; cite the calculation methods and study reports used."
  ],
  [
    "survival::coxph 方法文档", "survival::coxph method documentation", "Documentation de la méthode survival::coxph", "Документация метода survival::coxph", "Documentación del método survival::coxph", "survival::coxph method documentation", "Documentação do método survival::coxph", "Methodendokumentation zu survival::coxph", "Документација методе survival::coxph", "survival::coxph method documentation"
  ],
  [
    "。该书提供概念指导，并未验证这一具体个体参与者数据模型。",
    ". The book provides conceptual guidance but does not validate this exact IPD fit."
  ],
  [
    "，第 2 版第 39 章，第 354–355 页；Hua 等（2017），DOI 10.1002/sim.7171，说明了为何须区分研究内与跨研究的治疗交互。请核对原始方法和研究报告。",
    ", 2nd ed., ch. 39, pp. 354–355; Hua et al. (2017), DOI 10.1002/sim.7171, explains why within- and across-study treatment interactions must be separated. Verify the original methods and study reports."
  ],
  [
    "领域及整体判断由评价者录入。本表单不执行官方信号问题算法。",
    "Domain and overall judgements are entered by the reviewer. This form does not implement the official signalling-question algorithm."
  ],
  [
    "使用当前分析的比较组、结局、时间点和效应指标，以及当前评价者保存的整体判断。请选择要排除的偏倚风险等级。排除前后使用相同的分析模型。若同一研究保存了多个结果版本，系统无法确定对应的偏倚风险评价，因而无法进行分析。",
    "Uses the current analysis comparison, outcome, time point and measure, plus this reviewer's recorded overall judgments. Choose labels to exclude; the original and restricted analyses use the same model. Results with multiple saved variants per study cannot yet be linked unambiguously to a RoB assessment and are rejected."
  ],
  [
    "选择合并模型",
    "Choose synthesis model"
  ],
  [
    "随机效应（DL）",
    "Random effects (DL)"
  ],
  [
    "随机效应（PM）",
    "Random effects (PM)"
  ],
  [
    "随机效应（REML）",
    "Random effects (REML)"
  ],
  [
    "选择区间方法",
    "Choose interval method"
  ],
  ["比较完整样本与排除后样本", "Compare the full and post-exclusion samples", "Comparer avant et après exclusion", "Сравнить полную выборку с выборкой после исключения", "Comparar antes y después de la exclusión", "全研究と判定に基づく除外後を比較", "Comparar antes e após a exclusão", "Vollständige Stichprobe mit der Stichprobe nach Ausschlüssen vergleichen", "Упоредити потпуни узорак са узорком након искључења", "전체 연구와 판단별 제외 후 비교"],
  [
    "偏倚风险判断不是数值化质量权重。偏倚评价与敏感性分析请核对 Cochrane Handbook 第 8、10 章；引用评价框架、合并方法和研究报告。排除研究会改变分析样本，不能据此确证偏倚导致了结果。",
    "Risk-of-bias judgments are not numeric quality weights. See Cochrane Handbook ch. 8 and ch. 10 for risk-of-bias assessment and sensitivity analysis; verify the original guidance and cite the assessment framework, synthesis method and study reports. Exclusion changes the analysis set and cannot establish that bias caused a result."
  ],
  [
    "双变量合并",
    "Bivariate synthesis"
  ],
  [
    "导出诊断图 SVG",
    "Export diagnostic plot SVG"
  ],
  [
    "阳性和阴性似然比由同一拟合的敏感度与特异度推导。近似 95% 区间使用拟合均值参数的协方差，包括其相关。研究间异质性不能替代估计协方差。",
    "LR+ and LR− are derived from the same fitted sensitivity and specificity. The approximate 95% intervals use the covariance of the fitted mean parameters, including their correlation. Between-study heterogeneity is not substituted for estimation covariance."
  ],
  [
    "导出似然比 JSON",
    "Export likelihood-ratio JSON"
  ],
  [
    "似然比须结合具体场景的检验前概率，才能计算检验后概率（Fagan 列线图／贝叶斯公式）。本面板仅报告比值。请核对 Cochrane DTA Handbook 1.0 版（2010）第 10 章，第 10.2.3.3、10.4.2、10.5.2 节，并在发表时引用方法。",
    "Likelihood ratios require a setting-specific pre-test probability to calculate post-test probability (Fagan nomogram / Bayes). This panel reports ratios only. Check Cochrane DTA Handbook v1.0 (2010), ch. 10, §§10.2.3.3, 10.4.2 and 10.5.2; verify the original methods and cite them when publishing."
  ],
  [
    "仅供探索性比较：分别合并两种似然比会忽略相关，可能产生不相容的汇总。优先采用上方双变量汇总点推导的似然比。请明确指定当前检验、目标疾病、阈值及参照标准。",
    "Exploratory comparison only: separate LR pooling ignores their correlation and can produce incompatible summaries. Prefer LR derived at the bivariate summary point above. Uses the selected index test, target condition, threshold and reference standard; specify all four."
  ],
  ["固定效应逆方差", "Fixed-effect inverse variance", "Effet fixe avec pondération par l’inverse de la variance", "Модель с фиксированным эффектом и обратными дисперсионными весами", "Efecto fijo con ponderación por varianza inversa", "固定効果の逆分散法", "Efeito fixo com ponderação pelo inverso da variância", "Inverse-Varianz-Modell mit festem Effekt", "Модел фиксног ефекта са пондерима обрнуте варијансе", "고정 효과 역분산법"],
  [
    "随机效应（DerSimonian–Laird）",
    "Random effects (DerSimonian–Laird)"
  ],
  [
    "选择零单元格处理",
    "Choose zero-cell policy"
  ],
  [
    "排除含零单元格的表",
    "Exclude tables containing a zero"
  ],
  [
    "仅对含零单元格的表，四格均加 0.5",
    "Add 0.5 to all four cells of zero-containing tables only"
  ],
  [
    "置信水平（%）",
    "Confidence level (%)"
  ],
  [
    "比较研究似然比",
    "Compare study likelihood ratios"
  ],
  [
    "导出探索性似然比审计（JSON）",
    "Export exploratory LR audit (JSON)"
  ],
  [
    "这是拟合双变量模型的等价参数化：每项研究一个阈值，不含协变量。不重新拟合，也不额外估计不确定性。形状参数 β = 0 对应对称的 SROC。",
    "Equivalent parameterization of the fitted bivariate model: one threshold per study, without covariates. No refitting or additional uncertainty estimation. Shape β = 0 corresponds to a symmetric SROC."
  ],
  [
    "请核对 Cochrane Handbook for Systematic Reviews of Diagnostic Test Accuracy 1.0 版（2010）第 10 章，第 10.5.2.3 节，26–27 页。解释前核对符号及版本；发表时引用模型、变换和研究报告。",
    "Check the original Cochrane Handbook for Systematic Reviews of Diagnostic Test Accuracy, version 1.0 (2010), ch. 10, §10.5.2.3, pp. 26–27. Verify notation and edition before interpretation; cite the model, transformation and study reports when publishing."
  ],
  [
    "至少使用十项独立研究，每项一个可比数值阈值，且至少三个不同阈值。上方检验、目标疾病及参照标准定义分析范围。某研究有多个已存阈值时，可在下方映射中指定唯一阈值。阈值单位和方向须一致。",
    "Use at least ten independent studies with one comparable numeric threshold each and at least three distinct values. The index test, target condition and reference standard above define the analysis. If a study has multiple saved thresholds, choose exactly one in the optional mapping below. Threshold units and direction must match."
  ],
  [
    "可选：以研究编号为键的阈值选择 JSON",
    "Optional threshold choice JSON keyed by study ID"
  ],
  [
    "运行探索性阈值元回归",
    "Run exploratory threshold meta-regression"
  ],
  [
    "此研究层面的双变量模型估计 logit 敏感度和特异度尺度上的关联；不能证明仅改变阈值就造成观察到的差异。请核对 Cochrane",
    "This bivariate study-level model estimates associations on logit sensitivity and specificity scales; it does not show that changing threshold alone causes the observed difference. Check the Cochrane"
  ],
  [
    "，第 10 章，第 10.1.4.2 与 10.5.3.1 节，并核对原始研究报告。Borenstein 等（2021）第 49 章及 Cooper 等（2019）第 21 章仅提供诊断准确性范围或阅读线索，不是本模型的校准依据。发表时引用诊断模型和数据来源。",
    ", ch. 10, §§10.1.4.2 and 10.5.3.1, and verify the original source reports. Borenstein et al. (2021), ch. 49 and Cooper et al. (2019), ch. 21 provide DTA scope or reading leads, not calibration for this model. Cite the DTA model and data sources when publishing."
  ],
  [
    "双变量二项 logit 正态随机效应模型见 Chu 与 Cole（2006），DOI 10.1016/j.jclinepi.2006.06.011，以及 Cochrane",
    "For the bivariate binomial-logit normal random-effects model, see Chu & Cole (2006), DOI 10.1016/j.jclinepi.2006.06.011, and the Cochrane"
  ],
  [
    "，第 10 章。Borenstein（2021）第 49 章及 Cooper 等（2019）第 21 章仅提供范围或延伸阅读，未校准本模块的 11 点求积或 Wald 区间。",
    ", ch. 10. Borenstein (2021), ch. 49 and Cooper et al. (2019), ch. 21 provide scope or further-reading leads only; they do not calibrate this module's 11-point quadrature or Wald intervals."
  ],
  [
    "记录研究发现、原文引语及来源定位，再将有依据的发现归类并形成综合发现。",
    "Record findings with their source quotation and locator, then group supported findings into categories and synthesized findings."
  ],
  [
    "综合类别",
    "Synthesize categories"
  ],
  [
    "分析工作区",
    "Analysis workspace"
  ],
  [
    "分析目录",
    "Analysis directory"
  ],
  [
    "查找分析方法", "Find an analysis", "Rechercher une analyse", "Поиск метода анализа", "Buscar un análisis", "解析方法を検索", "Buscar uma análise", "Analyseverfahren suchen", "Потражи метод анализе", "분석 방법 찾기"
  ],
  [
    "未找到匹配的方法",
    "No matching methods"
  ],
  ["合并分析", "Meta-analysis", "Méta-analyse", "Метаанализ", "Metaanálisis", "メタ解析", "Metanálise", "Metaanalyse", "Метаанализа", "메타분석"],
  ["合并结果", "Pooled results", "Résultat regroupé", "Объединённый результат", "Resultado combinado", "統合結果", "Resultado combinado", "Gepooltes Ergebnis", "Обједињени резултат", "통합 결과"],
  ["效应量与合并分析", "Effect sizes and synthesis", "Effets et synthèse", "Эффекты и объединённый анализ", "Efectos y síntesis", "効果量と統合解析", "Efeitos e síntese", "Effekte und Synthese", "Ефекти и синтеза", "효과크기와 통합 분석"],
  [
    "结果",
    "Results"
  ],
  [
    "模型与区间比较",
    "Model & interval comparison"
  ],
  [
    "研究诊断",
    "Study diagnostics"
  ],
  [
    "方法与引用",
    "Methods & citations"
  ],
  [
    "当前结果", "Current result", "Résultat actuel", "Текущий результат", "Resultado actual", "現在の結果", "Resultado atual", "Aktuelles Ergebnis", "Тренутни резултат", "현재 결과"
  ],
  [
    "上次运行结果", "Previous result", "Résultat de l’exécution précédente", "Результат предыдущего запуска", "Resultado de la ejecución anterior", "前回の実行結果", "Resultado da execução anterior", "Ergebnis des vorherigen Laufs", "Резултат претходног покретања", "이전 실행 결과"
  ],
  [
    "运行记录", "Run record", "Historique des exécutions", "Запись о запуске", "Historial de ejecuciones", "実行記録", "Histórico de execuções", "Laufprotokoll", "Запис о покретању", "실행 기록"
  ],
  [
    "未运行",
    "Not run"
  ],
  [
    "等待运行",
    "Ready to analyse"
  ],
  [
    "先确认分析范围和模型，再运行合并分析。",
    "Confirm the analysis scope and model, then run the synthesis."
  ],
  [
    "结果将显示合并效应、区间和森林图。此处不会生成示例数据。",
    "The result will show the pooled effect, interval and forest plot. No sample data are generated here."
  ],
  [
    "模型配置",
    "Model configuration"
  ],
  [
    "已应用的模型", "Applied model", "Modèle appliqué", "Применённая модель", "Modelo aplicado", "適用済みモデル", "Modelo aplicado", "Angewandtes Modell", "Примењени модел", "적용된 모형"
  ],
  [
    "编辑模型",
    "Edit model"
  ],
  [
    "应用设置",
    "Apply settings"
  ],
  [
    "取消",
    "Cancel"
  ],
  [
    "取消修改",
    "Discard changes"
  ],
  [
    "返回结果", "Back to result", "Retour au résultat", "Вернуться к результату", "Volver al resultado", "結果に戻る", "Voltar ao resultado", "Zurück zum Ergebnis", "Назад на резултат", "결과로 돌아가기"
  ],
  [
    "未应用的修改", "Unapplied changes", "Modifications non appliquées", "Не применённые изменения", "Cambios sin aplicar", "未適用の変更", "Alterações não aplicadas", "Nicht angewandte Änderungen", "Непримењене измене", "적용되지 않은 변경사항"
  ],
  [
    "配置草稿", "Configuration draft", "Brouillon de configuration", "Черновик конфигурации", "Borrador de configuración", "設定の下書き", "Rascunho da configuração", "Konfigurationsentwurf", "Нацрт конфигурације", "설정 초안"
  ],
  [
    "修改仅在点击“应用设置”后生效。",
    "Changes take effect only after you choose Apply settings."
  ],
  [
    "应用设置不会自动运行分析。", "Applying settings does not run the analysis.", "L’application des paramètres ne lance pas l’analyse.", "Применение настроек не запускает анализ.", "Aplicar la configuración no ejecuta el análisis.", "設定を適用しても解析は実行されません。", "Aplicar as configurações não executa a análise.", "Einstellungen werden angewendet, ohne die Analyse auszuführen.", "Примена подешавања не покреће анализу.", "설정을 적용해도 분석은 실행되지 않습니다."
  ],
  [
    "未应用的模型修改已保留。", "Your unapplied model changes have been retained.", "Les modifications non appliquées au modèle ont été conservées.", "Неприменённые изменения модели сохранены.", "Se conservaron los cambios del modelo que aún no se habían aplicado.", "未適用のモデル変更は保持されています。", "As alterações do modelo que não foram aplicadas foram mantidas.", "Ihre noch nicht angewendeten Modelländerungen wurden beibehalten.", "Непримењене измене модела су сачуване.", "적용하지 않은 모델 변경사항이 유지되었습니다."
  ],
  [
    "设置已更新，以下仍为上次运行结果。",
    "Settings have changed. The result below is from the previous run."
  ],
  [
    "重新运行",
    "Run again"
  ],
  [
    "运行合并分析",
    "Run synthesis"
  ],
  [
    "运行分析",
    "Run analysis"
  ],
  [
    "正在计算", "Running", "Calcul en cours", "Выполняется", "En ejecución", "実行中", "Em execução", "Wird ausgeführt", "Израчунавање", "실행 중"
  ],
  [
    "运行失败", "Run failed", "Échec de l’exécution", "Сбой запуска", "Error en la ejecución", "実行に失敗しました", "Falha na execução", "Ausführung fehlgeschlagen", "Покретање није успело", "실행 실패"
  ],
  [
    "导出", "Export", "Exporter", "Экспорт", "Exportar", "エクスポート", "Exportar", "Export", "Извоз", "내보내기"
  ],
  [
    "图表与报告",
    "Figure & reports"
  ],
  [
    "数据与审计记录",
    "Data & audit records"
  ],
  [
    "导出当前森林图",
    "Export current forest plot"
  ],
  [
    "报告会按已应用的设置重新计算。",
    "Reports are recomputed using the applied settings."
  ],
  [
    "重新计算并导出 Word",
    "Recompute & export Word"
  ],
  [
    "重新计算并导出 PowerPoint",
    "Recompute & export PowerPoint"
  ],
  [
    "重新计算并导出 LaTeX",
    "Recompute & export LaTeX"
  ],
  [
    "导出合并审计 CSV",
    "Export synthesis audit CSV"
  ],
  [
    "森林图",
    "Forest plot"
  ],
  [
    "显示设置",
    "Display settings"
  ],
  [
    "图形样式", "Figure appearance", "Apparence de la figure", "Внешний вид рисунка", "Aspecto de la figura", "図の表示", "Aparência da figura", "Darstellung der Abbildung", "Изглед слике", "그림 모양"
  ],
  [
    "完成",
    "Done"
  ],
  [
    "显示设置立即应用，不改变统计模型。", "Display changes apply immediately and do not change the statistical model.", "Les paramètres d’affichage s’appliquent immédiatement et ne modifient pas le modèle statistique.", "Изменения отображения применяются сразу и не меняют статистическую модель.", "Los cambios de visualización se aplican de inmediato y no modifican el modelo estadístico.", "表示設定はすぐに反映され、統計モデルは変更されません。", "As alterações de exibição são aplicadas imediatamente e não alteram o modelo estatístico.", "Änderungen an der Anzeige werden sofort übernommen und ändern das statistische Modell nicht.", "Измене приказа се примењују одмах и не мењају статистички модел.", "표시 설정은 즉시 적용되며 통계 모형은 변경되지 않습니다."
  ],
  [
    "纳入研究", "Included studies", "Études incluses", "Включённые исследования", "Estudios incluidos", "採用研究", "Estudos incluídos", "Eingeschlossene Studien", "Укључене студије", "포함된 연구"
  ],
  [
    "所选数据", "Selected data", "Données sélectionnées", "Выбранные данные", "Datos seleccionados", "選択したデータ", "Dados selecionados", "Ausgewählte Daten", "Изабрани подаци", "선택한 자료"
  ],
  [
    "分析范围",
    "Analysis scope"
  ],
  [
    "比较组",
    "Comparison"
  ],
  [
    "结局",
    "Outcomes",
    "Critères de jugement",
    "Исходы",
    "Desenlaces",
    "アウトカム",
    "Desfechos",
    "Endpunkte",
    "Исходи",
    "연구 결과 변수"
  ],
  [
    "时间点",
    "Time point"
  ],
  [
    "效应指标",
    "Effect measure"
  ],
  [
    "研究（仅用于录入）",
    "Study (data entry only)"
  ],
  [
    "当前范围按比较组、结局、时间点和效应指标筛选，不按单个研究筛选。",
    "The analysis is filtered by comparison, outcome, time point and effect measure, not by the entry study selector."
  ],
  [
    "合并效应",
    "Pooled effect"
  ],
  [
    "95% 置信区间",
    "95% confidence interval"
  ],
  [
    "研究间方差", "Between-study variance", "Variance inter-études", "Межисследовательская дисперсия", "Varianza entre estudios", "研究間分散", "Variância entre estudos", "Zwischenstudienvarianz", "Варијанса између студија", "연구 간 분산"
  ],
  [
    "预测区间",
    "Prediction interval"
  ],
  [
    "异质性说明",
    "Heterogeneity details"
  ],
  [
    "方法依据", "Method basis", "Fondement méthodologique", "Методологическая основа", "Base metodológica", "方法の根拠", "Base metodológica", "Methodische Grundlage", "Методолошка основа", "방법 근거"
  ],
  [
    "本次实际采用的方法",
    "Methods used in this run"
  ],
  [
    "尚未运行；以下为候选方法说明。",
    "Not run yet; the following describes the available methods."
  ],
  [
    "参考方法说明",
    "Reference methods"
  ],
  [
    "查看原始计算记录",
    "View original computation record"
  ],
  [
    "技术记录（原始字段）", "Technical record (original fields)", "Enregistrement technique (champs d’origine)", "Техническая запись (исходные поля)", "Registro técnico (campos originales)", "技術記録（元のフィールド）", "Registro técnico (campos originais)", "Technischer Datensatz (Originalfelder)", "Технички запис (изворна поља)", "기술 기록(원래 필드)"
  ],
  [
    "原始字段保留用于核查，不作为界面文案翻译。",
    "Original fields are preserved for auditing, not translated as interface text."
  ],
  [
    "所选研究及来源：", "Selected studies and sources:", "Études et sources sélectionnées :", "Выбранные исследования и источники:", "Estudios y fuentes seleccionados:", "選択した研究と出典：", "Estudos e fontes selecionados:", "Ausgewählte Studien und Quellen:", "Изабране студије и извори:", "선택한 연구 및 출처:"
  ],
  [
    "所选研究与来源",
    "Selected studies & sources"
  ],
  [
    "方法说明与限制", "Methods and limitations", "Méthodes et limites", "Методы и ограничения", "Métodos y limitaciones", "方法と限界", "Métodos e limitações", "Methoden und Einschränkungen", "Методе и ограничења", "방법 및 한계"
  ],
  [
    "复制方法说明",
    "Copy method notes"
  ],
  [
    "已复制", "Copied", "Copié", "Скопировано", "Copiado", "コピーしました", "Copiado", "Kopiert", "Копирано", "복사됨"
  ],
  [
    "复制失败，请手动选择文本。", "Copy failed. Select the text to copy it manually.", "Échec de la copie. Sélectionnez le texte manuellement.", "Не удалось скопировать. Выделите текст и скопируйте его вручную.", "No se pudo copiar. Seleccione el texto manualmente.", "コピーできませんでした。手動でテキストを選択してください。", "Não foi possível copiar. Selecione o texto manualmente.", "Kopieren fehlgeschlagen. Markieren Sie den Text, um ihn manuell zu kopieren.", "Копирање није успело. Изаберите текст да бисте га копирали ручно.", "복사하지 못했습니다. 텍스트를 직접 선택하세요."
  ],
  [
    "候选方法参考", "Candidate method references", "Références des méthodes envisagées", "Возможные ссылки на методы", "Referencias de métodos candidatos", "候補となる方法の参考文献", "Referências de métodos candidatos", "Kandidaten für Methodenreferenzen", "Кандидатске референце метода", "후보 방법 참고문헌"
  ],
  [
    "查看完整来源", "View full sources", "Afficher toutes les informations sur la source", "Показать полные сведения об источнике", "Ver toda la información de la fuente", "出典情報をすべて表示", "Ver todas as informações da fonte", "Vollständige Quellenangaben anzeigen", "Прикажи све податке о извору", "전체 출처 정보 보기"
  ],
  ["研究间方差估计比较", "Compare between-study variance estimators", "Comparer les estimateurs d’hétérogénéité", "Сравнить методы оценки межисследовательской дисперсии", "Comparar estimadores de heterogeneidad", "研究間分散の推定量を比較", "Comparar estimadores de heterogeneidade", "Schätzer der Zwischenstudienvarianz vergleichen", "Упореди методе за процену варијансе између студија", "연구 간 분산 추정량 비교"],
  [
    "比较 DL、PM 和 REML",
    "Compare DL, PM and REML"
  ],
  [
    "τ² 区间",
    "τ² intervals"
  ],
  ["计算 τ² 的 95% REML 轮廓区间", "Calculate the 95% REML profile interval for τ²", "Calculer l'intervalle de profil REML à 95 % pour τ²", "Рассчитать 95% профильный интервал REML для τ²", "Calcular intervalo de perfil REML del 95 % para τ²", "τ² の 95% REML プロファイル区間を計算", "Calcular intervalo de perfil REML de 95% para τ²", "95%-REML-Profilintervall für τ² berechnen", "Израчунај 95% REML профилни интервал за τ²", "τ²의 95% REML 프로파일 구간 계산"],
  [
    "效应与区间方法",
    "Effect & interval methods"
  ],
  ["比较模型与区间方法的敏感性", "Compare model and interval sensitivity", "Comparer la sensibilité des modèles et méthodes d'intervalle", "Сравнить чувствительность моделей и методов интервалов", "Comparar la sensibilidad entre modelos y métodos de intervalo", "モデルと区間法による感度を比較", "Comparar a sensibilidade entre modelos e métodos de intervalo", "Sensitivität zwischen Modellen und Intervallmethoden vergleichen", "Упореди осетљивост модела и метода интервала", "모형과 구간 방법별 민감도 비교"],
  [
    "运行方法比较", "Run method comparison", "Lancer la comparaison des méthodes", "Сравнить методы", "Ejecutar la comparación de métodos", "方法の比較を実行", "Executar a comparação de métodos", "Methodenvergleich ausführen", "Покрени поређење метода", "방법 비교 실행"
  ],
  [
    "敏感性分析应依据预先规定的比较，不根据显著性挑选结果。",
    "Use prespecified sensitivity comparisons; do not select a result based on significance."
  ],
  ["留一法分析", "Leave-one-study-out", "Analyse par retrait d'une étude", "Анализ с исключением по одному", "Análisis de exclusión uno a uno", "1研究除外解析", "Análise de exclusão um a um", "Leave-one-out-Analyse", "Анализа изостављањем једне студије", "한 연구씩 제외 분석"],
  [
    "研究影响诊断",
    "Study influence diagnostics"
  ],
  [
    "逐研究删除并重新拟合，检查单项研究对结果的影响。",
    "Delete one study at a time and refit to examine its influence."
  ],
  [
    "诊断值较大不是自动排除研究的理由。",
    "A large diagnostic value is not an automatic reason to exclude a study."
  ],
  [
    "贝叶斯随机效应合并",
    "Bayesian random-effects synthesis"
  ],
  [
    "贝叶斯先验敏感性",
    "Bayesian prior sensitivity"
  ],
  [
    "查看", "View", "Afficher", "Показать", "Ver", "表示", "Ver", "Anzeigen", "Прикажи", "보기"
  ],
  [
    "收起", "Hide", "Masquer", "Скрыть", "Ocultar", "非表示", "Ocultar", "Ausblenden", "Сакриј", "숨기기"
  ],
  ["查看原始信息", "View original message", "Afficher le message original", "Показать исходное сообщение", "Ver mensaje original", "元のメッセージを表示", "Ver mensagem original", "Originalnachricht anzeigen", "Прикажи изворну поруку", "원본 메시지 보기"],
  [
    "方法返回了补充说明；请展开核对原文。", "The method returned additional information. Expand to review the original text.", "La méthode a renvoyé des informations complémentaires ; développez la section pour consulter le texte original.", "Метод вернул дополнительную информацию. Разверните подробности, чтобы проверить исходный текст.", "El método devolvió información adicional; despliegue la sección para consultar el texto original.", "方法から補足情報が返されました。展開して原文を確認してください。", "O método retornou informações adicionais; expanda a seção para consultar o texto original.", "Die Methode hat zusätzliche Informationen zurückgegeben. Öffnen Sie die Details, um den Originaltext zu prüfen.", "Метода је вратила додатне информације. Проширите детаље да бисте проверили изворни текст.", "방법에서 추가 설명을 반환했습니다. 펼쳐서 원문을 확인하세요."
  ],
  ["请求未完成，请检查输入或展开错误详情。", "The request could not be completed. Check your inputs or expand the error details.", "La demande n’a pas abouti. Vérifiez les données saisies ou développez les détails de l’erreur.", "Не удалось выполнить запрос. Проверьте введённые данные или откройте подробности ошибки.", "No se pudo completar la solicitud. Revise los datos o despliegue los detalles del error.", "リクエストを完了できませんでした。入力内容を確認するか、エラーの詳細を開いてください。", "Não foi possível concluir a solicitação. Confira os dados ou expanda os detalhes do erro.", "Die Anfrage konnte nicht abgeschlossen werden. Prüfen Sie Ihre Eingaben oder öffnen Sie die Fehlerdetails.", "Захтев није довршен. Проверите унос или отворите детаље грешке.", "요청을 완료하지 못했습니다. 입력을 확인하거나 오류 세부 정보를 펼치세요."],
  [
    "固定效应 · 共同效应",
    "Fixed effect · common effect"
  ],
  [
    "随机效应 · DL",
    "Random effects · DL"
  ],
  [
    "随机效应 · PM",
    "Random effects · PM"
  ],
  [
    "随机效应 · REML",
    "Random effects · REML"
  ],
  [
    "正态 / Wald · 95%",
    "Normal / Wald · 95%"
  ],
  [
    "修正 HKSJ · 95%（随机效应）",
    "Modified HKSJ · 95% (random effects)"
  ],
  [
    "请先选择合并模型。", "Choose a synthesis model before running this analysis.", "Sélectionnez un modèle de synthèse avant de lancer cette analyse.", "Перед запуском анализа выберите модель синтеза.", "Seleccione un modelo de síntesis antes de ejecutar este análisis.", "解析を実行する前に統合モデルを選択してください。", "Selecione um modelo de síntese antes de executar esta análise.", "Wählen Sie vor der Analyse ein Synthesemodell aus.", "Изаберите модел синтезе пре покретања анализе.", "분석을 실행하기 전에 통합 모형을 선택하세요."
  ],
  [
    "请先选择置信区间方法。", "Choose a confidence interval method before running this analysis.", "Sélectionnez une méthode d’intervalle de confiance avant de lancer cette analyse.", "Перед запуском анализа выберите метод построения доверительного интервала.", "Seleccione un método de intervalo de confianza antes de ejecutar este análisis.", "先に信頼区間の方法を選択してください。", "Selecione um método de intervalo de confiança antes de executar esta análise.", "Wählen Sie vor der Analyse ein Konfidenzintervallverfahren aus.", "Изаберите методу за интервал поверења пре покретања анализе.", "먼저 신뢰구간 방법을 선택하세요."
  ],
  [
    "请先选择效应指标。", "Choose an effect measure before running this analysis.", "Sélectionnez une mesure d’effet avant de lancer cette analyse.", "Перед запуском анализа выберите показатель эффекта.", "Seleccione una medida del efecto antes de ejecutar este análisis.", "先に効果指標を選択してください。", "Selecione uma medida de efeito antes de executar esta análise.", "Wählen Sie vor der Analyse ein Effektmaß aus.", "Изаберите меру ефекта пре покретања анализе.", "먼저 효과 지표를 선택하세요."
  ],
  [
    "修正 HKSJ 仅用于随机效应模型。", "Modified HKSJ requires a random-effects model.", "La méthode HKSJ modifiée nécessite un modèle à effets aléatoires.", "Модифицированный HKSJ применим только к модели случайных эффектов.", "El método HKSJ modificado requiere un modelo de efectos aleatorios.", "修正 HKSJ はランダム効果モデルでのみ使用できます。", "O método HKSJ modificado requer um modelo de efeitos aleatórios.", "Modifiziertes HKSJ ist nur für ein Random-Effects-Modell verfügbar.", "Измењени HKSJ примењује се само у моделу случајних ефеката.", "수정 HKSJ는 랜덤효과 모형에서만 사용할 수 있습니다."
  ],
  [
    "当前没有可用于合并的效应指标。", "No synthesis-ready effect measures are available.", "Aucune mesure d’effet ne peut être incluse dans une synthèse pour le moment.", "Нет показателей эффекта, доступных для синтеза.", "No hay medidas del efecto disponibles para la síntesis.", "統合解析に使用できる効果指標がありません。", "Não há medidas de efeito disponíveis para a síntese.", "Es sind keine Effektmaße für die Synthese verfügbar.", "Нема мера ефекта доступних за синтезу.", "통합 분석에 사용할 수 있는 효과 지표가 없습니다."
  ],
  [
    "比较期间所选结果发生变化，请重新运行。", "Selected results changed during comparison; run it again.", "Les résultats sélectionnés ont changé pendant la comparaison ; relancez l’analyse.", "Во время сравнения выбранные результаты изменились. Запустите сравнение ещё раз.", "Los resultados seleccionados cambiaron durante la comparación; vuelva a ejecutar el análisis.", "比較中に選択した結果が変更されました。もう一度実行してください。", "Os resultados selecionados mudaram durante a comparação; execute a análise novamente.", "Die ausgewählten Ergebnisse haben sich während des Vergleichs geändert. Führen Sie den Vergleich erneut aus.", "Изабрани резултати су се променили током поређења. Поново покрените поређење.", "비교 중 선택한 결과가 변경되었습니다. 다시 실행하세요."
  ],
  [
    "估计方法", "Estimator", "Estimateur", "Оцениватель", "Estimador", "推定方法", "Estimador", "Schätzer", "Процењивач", "추정 방법"
  ],
  [
    "合并效应及 95% 置信区间", "Pooled effect (95% CI)", "Effet combiné (IC à 95 %)", "Объединённый эффект и 95%-й доверительный интервал", "Efecto combinado (IC del 95 %)", "統合効果と95%信頼区間", "Efeito combinado (IC de 95%)", "Gepoolter Effekt und 95%-Konfidenzintervall", "Обједињени ефекат и 95% интервал поверења", "통합 효과 및 95% 신뢰구간"
  ],
  [
    "正在比较三种研究间方差估计方法…已等待 {0} 秒。", "Comparing three heterogeneity estimators… {0} s elapsed.", "Comparaison de trois estimateurs de la variance interétudes… {0} s écoulées.", "Сравнение трёх оценок межисследовательской дисперсии… прошло {0} с.", "Comparando tres estimadores de la varianza entre estudios… han transcurrido {0} s.", "3種類の研究間分散推定量を比較中… {0} 秒経過。", "Comparando três estimadores da variância entre estudos… {0} s decorridos.", "Drei Schätzer der Zwischenstudienvarianz werden verglichen… {0} s vergangen.", "Упоређују се три процењивача варијансе између студија… прошло је {0} s.", "세 가지 연구 간 분산 추정량을 비교 중… {0}초 경과."
  ],
  [
    "正在合并分析…已等待 {0} 秒。", "Synthesizing… {0} s elapsed.", "Méta-analyse en cours… {0} s écoulées.", "Выполняется синтез… прошло {0} с.", "Combinando resultados… {0} s transcurridos.", "統合中… {0} 秒経過。", "Combinando resultados… {0} s decorridos.", "Synthese läuft… {0} s vergangen.", "Синтеза је у току… прошло је {0} с.", "통합 중… {0}초 경과."
  ],
  [
    "正在载入研究与报告…已等待 {0} 秒。", "Loading studies and reports… {0} s elapsed.", "Chargement des études et des rapports… {0} s écoulées.", "Загрузка исследований и отчётов… прошло {0} с.", "Cargando estudios e informes… han transcurrido {0} s.", "研究と報告を読み込み中… {0} 秒経過。", "Carregando estudos e relatórios… {0} s decorridos.", "Studien und Berichte werden geladen… {0} s vergangen.", "Учитавање студија и извештаја… прошло је {0} с.", "연구와 보고서를 불러오는 중… {0}초 경과."
  ],
  [
    "{0} 项独立研究 · {1} · {2}", "{0} independent studies · {1} · {2}", "{0} études indépendantes · {1} · {2}", "{0} независимых исследований · {1} · {2}", "{0} estudios independientes · {1} · {2}", "独立した研究 {0} 件 · {1} · {2}", "{0} estudos independentes · {1} · {2}", "{0} unabhängige Studien · {1} · {2}", "{0} независних студија · {1} · {2}", "독립 연구 {0}건 · {1} · {2}"
  ],
  [
    "结果相近并不能验证模型假设。请核对原始报告，并引用实际使用的估计方法。", "Similar estimates do not validate model assumptions. Verify source reports and cite the estimator used.", "Des estimations similaires ne valident pas les hypothèses du modèle. Vérifiez les rapports sources et citez l’estimateur utilisé.", "Близкие оценки не подтверждают допущения модели. Проверьте исходные отчёты и укажите использованный метод оценивания.", "Que las estimaciones sean similares no valida los supuestos del modelo. Verifique los informes fuente y cite el estimador utilizado.", "推定値が近くても、モデルの仮定が妥当だとは確認できません。原資料の報告を確認し、実際に使用した推定方法を引用してください。", "Estimativas semelhantes não validam as suposições do modelo. Confira os relatórios de origem e cite o estimador utilizado.", "Ähnliche Schätzungen bestätigen die Modellannahmen nicht. Prüfen Sie die Quellenberichte und zitieren Sie den verwendeten Schätzer.", "Сличне процене не потврђују претпоставке модела. Проверите изворне извештаје и наведите коришћени процењивач.", "추정치가 비슷하다고 해서 모형 가정이 타당한 것은 아닙니다. 원자료 보고서를 확인하고 실제 사용한 추정 방법을 인용하세요."
  ],
  [
    "τ² 表示 {0} 分析尺度上的研究间方差。三次拟合均使用固定逆方差 Q={1}（自由度 {2}），但 τ² 估计方法不同。", "τ² is the between-study variance on the {0} analysis scale. All three fits use the same inverse-variance weighted fixed-effect Q={1} (df {2}); the τ² estimators differ.", "τ² est la variance inter-études sur l’échelle d’analyse {0}. Les trois ajustements utilisent le Q du modèle à effet fixe, pondéré par l’inverse de la variance d’échantillonnage, Q={1} (df {2}) ; les estimateurs de τ² diffèrent.", "τ² — межисследовательская дисперсия на аналитической шкале {0}. Во всех трёх моделях используется одно и то же Q={1} модели с фиксированным эффектом и весами, обратными выборочным дисперсиям (df {2}); методы оценки τ² различаются.", "τ² es la varianza entre estudios en la escala de análisis {0}. Los tres ajustes usan el Q del modelo de efectos fijos, ponderado por el inverso de la varianza de muestreo, Q={1} (gl {2}); los estimadores de τ² difieren.", "τ² は {0} 解析尺度上の研究間分散です。3つの適合はいずれも固定効果の逆分散重み付き Q={1}（自由度 {2}）を用いますが、τ² の推定方法は異なります。", "τ² é a variância entre estudos na escala de análise {0}. Os três ajustes usam o Q do modelo de efeitos fixos, ponderado pelo inverso da variância amostral, Q={1} (gl {2}); os estimadores de τ² diferem.", "τ² ist die Varianz zwischen Studien auf der Analyseskala {0}. Alle drei Anpassungen verwenden dasselbe Q={1} aus einem Fixed-Effect-Modell mit inverser Varianzgewichtung (df {2}); die τ²-Schätzer unterscheiden sich.", "τ² је варијанса између студија на аналитичкој скали {0}. Сва три прилагођавања користе исто Q={1} из модела са фиксним ефектом и тежинама обрнуто пропорционалним варијансама узорковања (df {2}); процењивачи τ² се разликују.", "τ²는 {0} 분석 척도에서의 연구 간 분산입니다. 세 적합 모두 고정효과 역분산 가중 Q={1}(자유도 {2})를 사용하지만 τ² 추정 방법은 서로 다릅니다."
  ],
  ["自然尺度", "Natural scale", "Échelle naturelle", "Естественная шкала", "Escala natural", "自然尺度", "Escala natural", "Natürliche Skala", "Природна скала", "자연 척도"],
  ["对数尺度", "log", "Échelle logarithmique", "Логарифмическая шкала", "Escala logarítmica", "対数尺度", "Escala logarítmica", "Logarithmische Skala", "Логаритамска скала", "로그 척도"],
  ["Fisher z 尺度", "fisher_z", "Échelle z de Fisher", "Шкала z Фишера", "Escala z de Fisher", "Fisher z 尺度", "Escala z de Fisher", "Fisher-z-Skala", "Фишерова z скала", "Fisher z 척도"],
  [
    "logit 尺度", "logit", "logit", "Шкала logit", "logit", "ロジット尺度", "logit", "Logit-Skala", "Логит скала", "로짓 척도"
  ],
  [
    "正态 95% 区间（分析尺度上估计值 ± 1.96 × SE）", "normal 95% (estimate ± 1.96 × SE on analysis scale)", "Intervalle normal à 95 % (estimation ± 1,96 × ET sur l’échelle d’analyse)", "Нормальный 95%-й интервал (оценка ± 1,96 × стандартная ошибка на аналитической шкале)", "Intervalo normal del 95 % (estimación ± 1,96 × EE en la escala de análisis)", "正規近似による95%区間（解析尺度での推定値 ± 1.96 × SE）", "Intervalo normal de 95% (estimativa ± 1,96 × EP na escala de análise)", "Normales 95%-Intervall (Schätzwert ± 1,96 × SE auf der Analyseskala)", "Нормални интервал од 95% (процена ± 1,96 × стандардна грешка на аналитичкој скали)", "정규근사 95% 구간(분석 척도의 추정치 ± 1.96 × SE)"
  ],
  ["固定效应逆方差模型", "fixed-effect inverse variance", "Modèle à effet fixe par variance inverse", "Модель с фиксированным эффектом и весами, обратными выборочным дисперсиям", "Modelo de efecto fijo por varianza inversa", "固定効果逆分散モデル", "Modelo de efeito fixo por variância inversa", "Fixed-Effect-Modell mit inverser Varianzgewichtung", "Модел са фиксним ефектом и тежинама обрнуто пропорционалним варијансама узорковања", "역분산 고정 효과 모형"],
  ["DerSimonian–Laird 随机效应", "DerSimonian-Laird random effects", "Effets aléatoires de DerSimonian–Laird", "Случайные эффекты DerSimonian–Laird", "Efectos aleatorios de DerSimonian–Laird", "DerSimonian–Laird ランダム効果", "Efeitos aleatórios de DerSimonian–Laird", "DerSimonian–Laird-Random-Effects", "Случајни ефекти DerSimonian–Laird", "DerSimonian–Laird 무작위 효과"],
  ["REML 随机效应", "restricted maximum likelihood random effects", "Effets aléatoires REML", "Случайные эффекты REML", "Efectos aleatorios REML", "REML ランダム効果", "Efeitos aleatórios REML", "REML-Random-Effects", "REML случајни ефекти", "REML 무작위 효과"],
  [
    "Wald 正态区间",
    "Wald normal interval"
  ],
  ["修正 Hartung–Knapp–Sidik–Jonkman t 区间", "modified Hartung-Knapp-Sidik-Jonkman t interval", "Intervalle t de Hartung–Knapp–Sidik–Jonkman modifié", "Модифицированный t-интервал Hartung–Knapp–Sidik–Jonkman", "Intervalo t de Hartung–Knapp–Sidik–Jonkman modificado", "修正 Hartung–Knapp–Sidik–Jonkman t 区間", "Intervalo t de Hartung–Knapp–Sidik–Jonkman modificado", "Modifiziertes Hartung–Knapp–Sidik–Jonkman-t-Intervall", "Модификовани Hartung–Knapp–Sidik–Jonkman t интервал", "수정 Hartung–Knapp–Sidik–Jonkman t 구간"],
  [
    "Higgins 型预测区间",
    "Higgins-type prediction interval"
  ],
  ["最大似然随机效应", "Maximum-likelihood random-effects model", "Effets aléatoires par maximum de vraisemblance", "Модель случайных эффектов, оценённая методом максимального правдоподобия", "Efectos aleatorios de máxima verosimilitud", "最尤ランダム効果", "Efeitos aleatórios de máxima verossimilhança", "Random-Effects-Modell mit Maximum-Likelihood-Schätzung", "Модел случајних ефеката процењен методом максималне веродостојности", "최대우도 무작위 효과"],
  ["合并效应 ML 轮廓似然区间", "pooled-effect ML profile likelihood interval", "Intervalle de vraisemblance profilée ML de l’effet combiné", "ML профильный интервал правдоподобия объединённого эффекта", "Intervalo de verosimilitud perfilada ML del efecto combinado", "統合効果 ML プロファイル尤度区間", "Intervalo de verossimilhança perfilada ML do efeito combinado", "ML-Profil-Likelihood-Intervall des gepoolten Effekts", "ML профилски интервал веродостојности обједињеног ефекта", "통합 효과 ML 프로파일 우도 구간"],
  ["可用", "Available", " disponibles", " доступны", " disponibles", " が使用可能", " disponíveis", " verfügbar", " су доступни", "사용 가능"],
  [
    "未收敛。",
    "Did not converge."
  ],
  [
    "没有返回结果", "no result returned", "Aucun résultat renvoyé", "Результат не получен", "No se devolvieron resultados", "結果が返されませんでした", "Nenhum resultado retornado", "Kein Ergebnis zurückgegeben", "Није добијен резултат", "결과가 반환되지 않았습니다"
  ],
  ["至少需要三项研究。", "needs at least three studies", "Au moins trois études sont nécessaires.", "Требуется не менее трёх исследований.", "Se requieren al menos tres estudios.", "少なくとも 3 件の研究が必要です。", "São necessários pelo menos três estudos.", "Mindestens drei Studien sind erforderlich.", "Потребне су најмање три студије.", "최소 3개 연구가 필요합니다."],
  [
    "上限不可用；该区间不是有限区间。",
    "Upper bound unavailable; not a finite interval."
  ],
  [
    "第一层参数自助法基本区间",
    "first-level parametric bootstrap basic interval"
  ],
  [
    "基本法", "basic", "de base", "Метод basic", "básico", "基本法", "básico", "Basic-Verfahren", "Метода basic", "기본법"
  ],
  [
    "基本法（反向百分位）",
    "Basic (reverse percentile)"
  ],
  [
    "请核对 Higgins 与 Thompson（2002）原文，并引用实际使用的估计量和区间方法。", "Check Higgins & Thompson (2002) and cite the estimator and interval method used.", "Consultez Higgins et Thompson (2002) et citez l’estimateur et la méthode d’intervalle utilisés.", "Сверьтесь с оригинальной работой Higgins & Thompson (2002) и укажите использованный метод оценивания и построения интервала.", "Consulte Higgins y Thompson (2002) y cite el estimador y el método de intervalo utilizados.", "Higgins と Thompson（2002）の原文を確認し、実際に使用した推定量と区間法を引用してください。", "Consulte Higgins e Thompson (2002) e cite o estimador e o método de intervalo utilizados.", "Prüfen Sie Higgins & Thompson (2002) im Original und zitieren Sie den verwendeten Schätzer und das Intervallverfahren.", "Проверите изворни рад Higgins & Thompson (2002) и наведите коришћени процењивач и методу за интервал.", "Higgins와 Thompson(2002) 원문을 확인하고 실제 사용한 추정량과 구간 방법을 인용하세요."
  ],
  [
    " 至 ", " to ", " à ", " по ", " a ", " から ", " a ", " bis ", " до ", " 부터 "
  ],
  [
    "{0}：{1}",
    "{0}: {1}",
    "{0} : {1}",
    "{0}: {1}",
    "{0}: {1}",
    "{0}：{1}",
    "{0}: {1}",
    "{0}: {1}",
    "{0}: {1}",
    "{0}: {1}"
  ],
  [
    "当前没有可复制的方法说明。", "There are no method notes to copy yet.", "Aucune note méthodologique à copier pour le moment.", "Пока нет примечаний о методах для копирования.", "Todavía no hay notas metodológicas que copiar.", "コピーできる方法メモはまだありません。", "Ainda não há notas metodológicas para copiar.", "Es gibt noch keine Methodennotizen zum Kopieren.", "Још нема белешки о методама за копирање.", "복사할 방법 메모가 아직 없습니다."
  ],
  [
    "设置已应用；运行分析以更新结果。", "Settings applied. Run the analysis to update the result.", "Paramètres appliqués. Lancez l’analyse pour mettre le résultat à jour.", "Настройки применены. Запустите анализ, чтобы обновить результат.", "Configuración aplicada. Ejecute el análisis para actualizar el resultado.", "設定を適用しました。結果を更新するには解析を実行してください。", "Configurações aplicadas. Execute a análise para atualizar o resultado.", "Einstellungen angewendet. Führen Sie die Analyse aus, um das Ergebnis zu aktualisieren.", "Подешавања су примењена. Покрените анализу да бисте ажурирали резултат.", "설정을 적용했습니다. 결과를 업데이트하려면 분석을 실행하세요."
  ],
  [
    "返回分析目录", "Back to analysis directory", "Retour au répertoire d’analyses", "Вернуться в каталог анализов", "Volver al directorio de análisis", "解析一覧に戻る", "Voltar ao diretório de análises", "Zurück zum Analyseverzeichnis", "Назад на каталог анализа", "분석 목록으로 돌아가기"
  ],
  [
    "打开分析目录",
    "Open analysis directory"
  ],
  [
    "关闭分析目录", "Close analysis directory", "Fermer le répertoire d’analyses", "Закрыть каталог анализов", "Cerrar el directorio de análisis", "解析一覧を閉じる", "Fechar o diretório de análises", "Analyseverzeichnis schließen", "Затвори каталог анализа", "분석 목록 닫기"
  ],
  [
    "区间方法比较", "Interval method comparison", "Comparaison des méthodes d’intervalle", "Сравнение методов построения интервалов", "Comparación de métodos de intervalos", "区間法の比較", "Comparação de métodos de intervalo", "Vergleich der Intervallmethoden", "Поређење метода за интервал", "구간 방법 비교"
  ],
  [
    "参考行", "Reference row", "Ligne de référence", "Референсная строка", "Fila de referencia", "参照行", "Linha de referência", "Referenzzeile", "Ред референце", "참조 행"
  ],
  [
    "未指定", "Not specified", "Non spécifié", "Не указано", "No especificado", "指定なし", "Não especificado", "Nicht angegeben", "Није наведено", "지정되지 않음"
  ],
  [
    "配置错误", "Configuration error", "Erreur de configuration", "Ошибка конфигурации", "Error de configuración", "設定エラー", "Erro de configuração", "Konfigurationsfehler", "Грешка у конфигурацији", "설정 오류"
  ],
  [
    "图形", "Figure", "Figure", "Рисунок", "Figura", "図", "Figura", "Abbildung", "Слика", "그림"
  ],
  [
    "数值表", "Values", "Valeurs", "Значения", "Valores", "数値", "Valores", "Werte", "Вредности", "값"
  ],
  [
    "研究",
    "Study"
  ],
  [
    "估计值",
    "Estimate"
  ],
  [
    "区间下限", "Lower bound", "Borne inférieure", "Нижняя граница интервала", "Límite inferior", "下限", "Limite inferior", "Untere Intervallgrenze", "Доња граница интервала", "하한"
  ],
  [
    "区间上限", "Upper bound", "Borne supérieure", "Верхняя граница интервала", "Límite superior", "上限", "Limite superior", "Obere Intervallgrenze", "Горња граница интервала", "상한"
  ],
  [
    "暂无森林图", "No forest plot yet", "Pas encore de diagramme en forêt", "Лесной график пока не построен", "Aún no hay gráfico de bosque", "フォレストプロットはまだありません", "Ainda não há gráfico de floresta", "Noch kein Forest-Plot", "Шумски график још није доступан", "포리스트 플롯이 아직 없습니다"
  ],
  [
    "显示全部分析", "Show all analyses", "Afficher toutes les analyses", "Показать все анализы", "Mostrar todos los análisis", "すべての解析を表示", "Mostrar todas as análises", "Alle Analysen anzeigen", "Прикажи све анализе", "모든 분석 표시"
  ],
  [
    "已应用", "Applied", "Appliqué", "Применено", "Aplicado", "適用済み", "Aplicado", "Angewandt", "Примењено", "적용됨"
  ],
  [
    "所选模型与区间不兼容。", "The selected model and interval method are incompatible.", "Le modèle sélectionné et la méthode d’intervalle sont incompatibles.", "Выбранная модель несовместима с методом построения интервала.", "El modelo seleccionado y el método de intervalo son incompatibles.", "選択したモデルと区間法は併用できません。", "O modelo selecionado e o método de intervalo são incompatíveis.", "Das ausgewählte Modell und das Intervallverfahren sind nicht miteinander vereinbar.", "Изабрани модел није компатибилан са методом за интервал.", "선택한 모형과 구간 방법은 함께 사용할 수 없습니다."
  ],
  ["方法学参考与引用提示（请查阅原书核对）", "Method references and citation guidance (check the original sources)", "Références et conseils de citation (vérifiez les ouvrages)", "Методические источники и рекомендации по цитированию (сверьте с книгами)", "Referencias y guía de citas (consulte los libros)", "方法論の参考文献と引用案内（原著を確認）", "Referências e orientação de citação (consulte os livros)", "Methodische Quellen und Zitierhinweise (Originalbücher prüfen)", "Методолошки извори и упутство за цитирање (проверите књиге)", "방법론 참고문헌 및 인용 안내(원서 확인)"],
  [
    "异质性：I²={0}%，固定逆方差 Q={1}（自由度 {2}）。τ²={3}；分析尺度：{4}。", "Heterogeneity: I²={0}%, fixed-effect Q={1} with inverse sampling-variance weights (df {2}). τ²={3}; analysis scale: {4}.", "Hétérogénéité : I²={0} %, Q du modèle à effet fixe, pondéré par l’inverse de la variance d’échantillonnage, Q={1} (df {2}). τ²={3} ; échelle d’analyse : {4}.", "Гетерогенность: I²={0}%, Q={1} модели с фиксированным эффектом и весами, обратными выборочным дисперсиям (df {2}). τ²={3}; аналитическая шкала: {4}.", "Heterogeneidad: I²={0} %, Q del modelo de efectos fijos, ponderado por el inverso de la varianza de muestreo, Q={1} (gl {2}). τ²={3}; escala de análisis: {4}.", "異質性：I²={0}%、固定効果の逆分散重み付き Q={1}（自由度 {2}）。τ²={3}；解析尺度：{4}。", "Heterogeneidade: I²={0}%, Q do modelo de efeitos fixos, ponderado pelo inverso da variância amostral, Q={1} (gl {2}). τ²={3}; escala de análise: {4}.", "Heterogenität: I²={0} %, Q={1} aus dem Fixed-Effect-Modell mit inverser Varianzgewichtung (df {2}). τ²={3}; Analyseskala: {4}.", "Хетерогеност: I²={0}%, Q={1} из модела са фиксним ефектом и тежинама обрнуто пропорционалним варијансама узорковања (df {2}). τ²={3}; аналитичка скала: {4}.", "이질성: I²={0}%, 고정효과 역분산 가중 Q={1}(자유도 {2}). τ²={3}; 분석 척도: {4}."
  ],
  [
    "I² 按 max(0, (Q−df)/Q) 计算；Q=0 时记为 0。请结合所用模型解释，并引用实际估计方法。", "I² = max(0, (Q−df)/Q), set to 0 when Q=0. Interpret in the model context and cite the estimator used.", "I² = max(0, (Q−df)/Q) et vaut 0 lorsque Q=0. Interprétez-le selon le modèle utilisé et citez l’estimateur employé.", "I² = max(0, (Q−df)/Q); при Q=0 значение принимается равным 0. Интерпретируйте его с учётом модели и укажите использованный метод оценивания.", "I² = max(0, (Q−df)/Q) y se fija en 0 cuando Q=0. Interprételo según el modelo utilizado y cite el estimador empleado.", "I² は max(0, (Q−df)/Q) で計算し、Q=0 の場合は 0 とします。使用したモデルの文脈で解釈し、実際の推定方法を引用してください。", "I² = max(0, (Q−df)/Q), definido como 0 quando Q=0. Interprete-o no contexto do modelo e cite o estimador utilizado.", "I² = max(0, (Q−df)/Q); bei Q=0 wird I² auf 0 gesetzt. Interpretieren Sie den Wert im Modellkontext und zitieren Sie den verwendeten Schätzer.", "I² = max(0, (Q−df)/Q); ако је Q=0, вредност је 0. Тумачите је у контексту модела и наведите коришћени процењивач.", "I²는 max(0, (Q−df)/Q)로 계산하며 Q=0이면 0으로 둡니다. 사용한 모형의 맥락에서 해석하고 실제 추정 방법을 인용하세요."
  ],
  [
    "统计结果与研究报告保留原始数值；方法引用须自行核对原文。", "Results and study reports retain their original values; verify method citations against the original sources.", "Les résultats statistiques et les rapports d’étude conservent leurs valeurs originales ; vérifiez les références méthodologiques dans les sources originales.", "Статистические результаты и отчёты исследований сохраняют исходные значения; сверяйте описания методов с первоисточниками.", "Los resultados estadísticos y los informes de los estudios conservan sus valores originales; verifique las citas metodológicas en las fuentes originales.", "統計結果と研究報告の数値は原値のまま保持されます。方法の引用は原典で確認してください。", "Os resultados estatísticos e os relatórios dos estudos mantêm os valores originais; confira as citações metodológicas nas fontes originais.", "Statistische Ergebnisse und Studienberichte behalten ihre Originalwerte; prüfen Sie die Methodenangaben anhand der Originalquellen.", "Статистички резултати и извештаји студија задржавају изворне вредности; проверите наводе о методама према изворним радовима.", "통계 결과와 연구 보고서의 값은 원래 수치 그대로 유지됩니다. 방법 인용은 원문에서 확인하세요."
  ],
  [
    "导出 Peters JSON",
    "Export Peters JSON"
  ],
  [
    "随机种子",
    "Random seed"
  ],
  [
    "参照模型", "Reference model", "Modèle de référence", "Референсная модель", "Modelo de referencia", "参照モデル", "Modelo de referência", "Referenzmodell", "Референтни модел", "기준 모형"
  ],
  ["固定效应逆方差模型", "fixed-effect inverse variance", "Modèle à effet fixe par variance inverse", "Модель с фиксированным эффектом и весами, обратными выборочным дисперсиям", "Modelo de efecto fijo por varianza inversa", "固定効果逆分散モデル", "Modelo de efeito fixo por variância inversa", "Fixed-Effect-Modell mit inverser Varianzgewichtung", "Модел са фиксним ефектом и тежинама обрнуто пропорционалним варијансама узорковања", "역분산 고정 효과 모형"],
  ["DerSimonian–Laird 随机效应", "DerSimonian-Laird random effects", "Effets aléatoires de DerSimonian–Laird", "Случайные эффекты DerSimonian–Laird", "Efectos aleatorios de DerSimonian–Laird", "DerSimonian–Laird ランダム効果", "Efeitos aleatórios de DerSimonian–Laird", "DerSimonian–Laird-Random-Effects", "Случајни ефекти DerSimonian–Laird", "DerSimonian–Laird 무작위 효과"],
  ["REML 随机效应", "restricted maximum likelihood random effects", "Effets aléatoires REML", "Случайные эффекты REML", "Efectos aleatorios REML", "REML ランダム効果", "Efeitos aleatórios REML", "REML-Random-Effects", "REML случајни ефекти", "REML 무작위 효과"],
  [
    "Wald 正态区间",
    "Wald normal interval"
  ],
  ["修正 Hartung–Knapp–Sidik–Jonkman t 区间", "modified Hartung-Knapp-Sidik-Jonkman t interval", "Intervalle t de Hartung–Knapp–Sidik–Jonkman modifié", "Модифицированный t-интервал Hartung–Knapp–Sidik–Jonkman", "Intervalo t de Hartung–Knapp–Sidik–Jonkman modificado", "修正 Hartung–Knapp–Sidik–Jonkman t 区間", "Intervalo t de Hartung–Knapp–Sidik–Jonkman modificado", "Modifiziertes Hartung–Knapp–Sidik–Jonkman-t-Intervall", "Модификовани Hartung–Knapp–Sidik–Jonkman t интервал", "수정 Hartung–Knapp–Sidik–Jonkman t 구간"],
  [
    "Higgins 型预测区间",
    "Higgins-type prediction interval"
  ],
  ["最大似然随机效应", "Maximum-likelihood random-effects model", "Effets aléatoires par maximum de vraisemblance", "Модель случайных эффектов, оценённая методом максимального правдоподобия", "Efectos aleatorios de máxima verosimilitud", "最尤ランダム効果", "Efeitos aleatórios de máxima verossimilhança", "Random-Effects-Modell mit Maximum-Likelihood-Schätzung", "Модел случајних ефеката процењен методом максималне веродостојности", "최대우도 무작위 효과"],
  ["合并效应 ML 轮廓似然区间", "pooled-effect ML profile likelihood interval", "Intervalle de vraisemblance profilée ML de l’effet combiné", "ML профильный интервал правдоподобия объединённого эффекта", "Intervalo de verosimilitud perfilada ML del efecto combinado", "統合効果 ML プロファイル尤度区間", "Intervalo de verossimilhança perfilada ML do efeito combinado", "ML-Profil-Likelihood-Intervall des gepoolten Effekts", "ML профилски интервал веродостојности обједињеног ефекта", "통합 효과 ML 프로파일 우도 구간"],
  [
    "研究数较少或 τ² 处于边界时，渐近似然比界限可能不准确。",
    "Asymptotic likelihood-ratio limits can be inaccurate with few studies or a boundary tau-squared estimate."
  ],
  [
    "低于无效值", "Below the null value", "inférieur à la valeur nulle", "Ниже значения, соответствующего отсутствию эффекта", "por debajo del valor nulo", "無効果の基準値より低い", "abaixo do valor nulo", "Unterhalb des Werts ohne Effekt", "Испод вредности која означава одсуство ефекта", "효과 없음 기준값보다 낮음"
  ],
  [
    "高于无效值", "Above the null value", "supérieur à la valeur nulle", "Выше значения, соответствующего отсутствию эффекта", "por encima del valor nulo", "無効果の基準値より高い", "acima do valor nulo", "Oberhalb des Werts ohne Effekt", "Изнад вредности која означава одсуство ефекта", "효과 없음 기준값보다 높음"
  ],
  [
    "跨越无效值", "Crosses the null value", "recoupe la valeur nulle", "Интервал охватывает значение, соответствующее отсутствию эффекта", "incluye el valor nulo", "無効果の基準値をまたぐ", "inclui o valor nulo", "Das Intervall umfasst den Wert ohne Effekt", "Интервал обухвата вредност која означава одсуство ефекта", "효과 없음 기준값을 포함함"
  ],
  ["修正 HKSJ 区间用于随机效应模型；主合并分析不接受固定效应 + HKSJ。此处仅供并列敏感性比较。", "The modified HKSJ interval is designed for random-effects models; primary synthesis does not accept a fixed-effect model paired with HKSJ. Shown here only for side-by-side sensitivity comparison.", "L’intervalle HKSJ modifié est conçu pour les modèles à effets aléatoires ; l’analyse principale n’accepte pas effet fixe + HKSJ. Affiché ici uniquement pour une comparaison de sensibilité.", "Модифицированный интервал HKSJ предназначен для моделей со случайными эффектами; в основном анализе не допускается сочетание модели с фиксированным эффектом и метода HKSJ. Здесь он показан только для сравнения чувствительности.", "El intervalo HKSJ modificado se diseñó para modelos de efectos aleatorios; el análisis principal no admite efecto fijo + HKSJ. Aquí se muestra solo para comparar sensibilidad.", "修正 HKSJ 区間はランダム効果モデル向けです。主解析では固定効果 + HKSJ を受け付けません。ここでは感度比較用に表示します。", "O intervalo HKSJ modificado foi concebido para modelos de efeitos aleatórios; a síntese principal não aceita efeito fixo + HKSJ. Aqui é mostrado apenas para comparação de sensibilidade.", "Das modifizierte HKSJ-Intervall ist für Random-Effects-Modelle vorgesehen; die Hauptsynthese akzeptiert kein Fixed-Effect-Modell in Verbindung mit HKSJ. Hier nur zum Sensitivitätsvergleich.", "Модификовани HKSJ интервал је намењен моделима са случајним ефектима; главна синтеза не прихвата комбинацију модела са фиксним ефектом и методе HKSJ. Овде је приказан само ради поређења осетљивости.", "수정 HKSJ 구간은 무작위 효과 모형용입니다. 주 합성은 고정 효과 + HKSJ를 허용하지 않으며, 여기서는 민감도 비교용으로만 표시합니다."],
  ["固定效应模型将 τ² 设为 0，因此该预测区间只反映同质性假设下新研究的抽样误差；报告时应使用随机效应预测区间。", "The fixed-effect model sets tau-squared to 0, so this prediction interval covers only the sampling variation of a new study under homogeneity; random-effect prediction intervals are the reportable ones.", "Le modèle à effet fixe fixe τ² à 0 ; cet intervalle ne couvre donc que l’erreur d’échantillonnage d’une nouvelle étude sous homogénéité. Rapportez les intervalles de prédiction à effets aléatoires.", "Модель с фиксированным эффектом задаёт τ²=0, поэтому интервал отражает только выборочную вариацию новой работы при однородности. Для отчёта используйте предиктивные интервалы случайных эффектов.", "El modelo de efecto fijo fija τ² en 0; este intervalo solo refleja la variación muestral de un nuevo estudio bajo homogeneidad. Informe los intervalos predictivos de efectos aleatorios.", "固定効果モデルでは τ²=0 となるため、この予測区間は同質性の下での新規研究の標本誤差のみを扱います。報告にはランダム効果の予測区間を用いてください。", "O modelo de efeito fixo define τ²=0; este intervalo cobre apenas a variação amostral de um novo estudo sob homogeneidade. Relate intervalos de predição de efeitos aleatórios.", "Das Fixed-Effect-Modell setzt τ² auf 0; dieses Vorhersageintervall umfasst daher nur die Stichprobenvariation einer neuen Studie unter Homogenität. Berichten Sie Random-Effects-Vorhersageintervalle.", "Модел са фиксним ефектом поставља τ²=0, па овај интервал обухвата само узорачку варијацију нове студије уз хомогеност. Прикажите предиктивне интервале случајних ефеката.", "고정 효과 모형은 τ²를 0으로 두므로 이 예측 구간은 동질성 가정하의 새 연구 표본 변동만 포함합니다. 무작위 효과 예측 구간을 보고하세요."],
  ["预测区间至少需要三项研究（t 分位数自由度为 k−2）。", "prediction intervals need at least three studies (t quantile with k - 2 df)", "Les intervalles de prédiction exigent au moins trois études (quantile t à k−2 degrés de liberté).", "Для предиктивных интервалов нужно не менее трёх исследований (квантиль t с df=k−2).", "Los intervalos de predicción requieren al menos tres estudios (cuantil t con k−2 grados de libertad).", "予測区間には少なくとも 3 件の研究が必要です（t 分位数の自由度は k−2）。", "Intervalos de predição requerem pelo menos três estudos (quantil t com k−2 graus de liberdade).", "Vorhersageintervalle benötigen mindestens drei Studien (t-Quantil mit k−2 Freiheitsgraden).", "За предиктивне интервале потребне су најмање три студије (t квантил са k−2 степена слободе).", "예측 구간에는 최소 3개 연구가 필요합니다 (t 분위수 자유도 k−2)."],
  ["至少需要三项研究。", "needs at least three studies", "Au moins trois études sont nécessaires.", "Требуется не менее трёх исследований.", "Se requieren al menos tres estudios.", "少なくとも 3 件の研究が必要です。", "São necessários pelo menos três estudos.", "Mindestens drei Studien sind erforderlich.", "Потребне су најмање три студије.", "최소 3개 연구가 필요합니다."],
  ["REML τ² 轮廓区间目前仅支持 95% 水平。", "profile REML tau-squared interval is implemented at level 0.95 only", "L’intervalle profilé REML de τ² n’est disponible qu’au niveau de 95 %.", "Профильный интервал REML для τ² доступен только на уровне 95 %.", "El intervalo de perfil REML de τ² solo está disponible al 95 %.", "REML τ² プロファイル区間は現在 95% のみ対応しています。", "O intervalo de perfil REML de τ² está disponível apenas a 95%.", "Das REML-Profilintervall für τ² ist derzeit nur für 95 % verfügbar.", "REML профилски интервал за τ² тренутно је доступан само на нивоу од 95%.", "REML τ² 프로파일 구간은 현재 95% 수준만 지원합니다."],
  [
    "上限不可用；该区间不是有限区间。",
    "Upper bound unavailable; not a finite interval."
  ],
  [
    "未收敛。",
    "Did not converge."
  ],
  ["可用", "Available", " disponibles", " доступны", " disponibles", " が使用可能", " disponíveis", " verfügbar", " су доступни", "사용 가능"],
  ["H 与 I² 转换区间至少需要三项研究。", "H and I-squared transformed intervals need at least three studies", "Les intervalles transformés H et I² exigent au moins trois études.", "Для преобразованных интервалов H и I² нужно не менее трёх исследований.", "Los intervalos transformados H e I² requieren al menos tres estudios.", "H と I² の変換区間には少なくとも 3 件の研究が必要です。", "Intervalos transformados H e I² requerem pelo menos três estudos.", "Transformierte H- und I²-Intervalle benötigen mindestens drei Studien.", "За трансформисане интервале H и I² потребне су најмање три студије.", "H 및 I² 변환 구간에는 최소 3개 연구가 필요합니다."],
  [
    "不同区间对是否跨越无效值的结论不一致。",
    "Intervals disagree on whether they cross the null. ",
    "Les intervalles ne concordent pas sur le franchissement de la valeur nulle. ",
    "Интервалы расходятся в оценке пересечения нулевого значения. ",
    "Los intervalos no coinciden en si cruzan el valor nulo. ",
    "区間ごとに帰無値をまたぐかどうかの結論が一致しません。",
    "Os intervalos divergem quanto ao cruzamento do valor nulo. ",
    "Die Intervalle widersprechen sich beim Überschreiten des Nulwerts. ",
    "Интервали се не слажу око преласка нулте вредности. ",
    "구간마다 귀무값을 가로지르는지에 대한 결론이 일치하지 않습니다. "
  ],
  [
    "第一层参数自助法百分位区间",
    "first-level parametric bootstrap percentile interval"
  ],
  [
    "第一层参数自助法基本区间",
    "first-level parametric bootstrap basic interval"
  ],
  [
    "REML τ² 轮廓似然区间",
    "REML profile likelihood interval for tau-squared"
  ],
  [
    "固定逆方差 Q 的非中心卡方反演（近似；DL 点估计）",
    "Noncentral chi-square inversion of fixed-effect Q using inverse sampling-variance weights (approximate; DL point estimate)"
  ],
  ["Viechtbauer（2007）τ² Q-profile 区间", "Viechtbauer (2007) Q-profile interval for tau-squared", "Intervalle Q-profile de τ² de Viechtbauer (2007)", "Q-profile интервал для τ² по Viechtbauer (2007)", "Intervalo Q-profile de τ² de Viechtbauer (2007)", "Viechtbauer（2007）τ² Q-profile 区間", "Intervalo Q-profile de τ² de Viechtbauer (2007)", "Viechtbauer-(2007)-Q-Profilintervall für τ²", "Viechtbauer (2007) Q-profile интервал за τ²", "Viechtbauer(2007) τ² Q-profile 구간"],
  ["Higgins 与 Thompson（2002）τ² 转换区间（H 界限经典型方差 (k−1)/C 映射）", "Higgins & Thompson (2002) transformed interval for tau-squared (H limits mapped through the typical variance (k-1)/C)", "Intervalle transformé de τ² de Higgins et Thompson (2002) (limites H converties via la variance typique (k−1)/C)", "Преобразованный интервал τ² Higgins и Thompson (2002) (границы H отображены через типичную дисперсию (k−1)/C)", "Intervalo transformado de τ² de Higgins y Thompson (2002) (límites H mapeados mediante varianza típica (k−1)/C)", "Higgins と Thompson（2002）τ² 変換区間（H 限界を典型分散 (k−1)/C で写像）", "Intervalo transformado de τ² de Higgins e Thompson (2002) (limites H mapeados pela variância típica (k−1)/C)", "Transformiertes τ²-Intervall nach Higgins und Thompson (2002) (H-Grenzen über typische Varianz (k−1)/C abgebildet)", "Трансформисани τ² интервал Higgins и Thompson (2002) (H границе мапиране преко типичне варијансе (k−1)/C)", "Higgins와 Thompson(2002) τ² 변환 구간 (H 한계를 전형적 분산 (k−1)/C로 변환)"],
  ["Higgins 与 Thompson（2002）τ² 转换区间", "Higgins & Thompson (2002) transformed interval for tau-squared", "Intervalle transformé de τ² de Higgins et Thompson (2002)", "Преобразованный интервал τ² Higgins и Thompson (2002)", "Intervalo transformado de τ² de Higgins y Thompson (2002)", "Higgins と Thompson（2002）τ² 変換区間", "Intervalo transformado de τ² de Higgins e Thompson (2002)", "Transformiertes τ²-Intervall nach Higgins und Thompson (2002)", "Трансформисани τ² интервал Higgins и Thompson (2002)", "Higgins와 Thompson(2002) τ² 변환 구간"],
  [
    "Higgins 与 Thompson（2002）转换区间",
    "Higgins & Thompson (2002) transformed interval"
  ],
  [
    "第一层参数自助法是条件性敏感性分析，不会重新生成研究间异质性。basic 区间请核对 Davison 与 Hinkley（1997）《Bootstrap Methods and their Application》第 5.6 式；报告时引用方法，并报告重复次数和随机种子。",
    "First-level parametric bootstrap is a conditional sensitivity analysis; it does not regenerate between-study heterogeneity. Check Davison & Hinkley (1997), Bootstrap Methods and their Application, eq. 5.6 for basic intervals; cite the method and report replicate count and seed."
  ],
  [
    "请先应用或取消模型修改。", "Apply or cancel the model changes first.", "Appliquez ou annulez d’abord les modifications du modèle.", "Сначала примените или отмените изменения модели.", "Aplique primero los cambios del modelo o descártelos.", "先にモデル変更を適用するか、取り消してください。", "Aplique ou cancele primeiro as alterações do modelo.", "Wenden Sie die Modelländerungen zuerst an oder verwerfen Sie sie.", "Најпре примените или откажите измене модела.", "먼저 모형 변경사항을 적용하거나 취소하세요."
  ],
  [
    "完整方法、限制和研究来源见“方法与引用”；计算输入保留于 SVG 元数据。", "See Methods & citations for full methods, limitations and study sources; calculation inputs are retained in the SVG metadata.", "Pour les méthodes complètes, les limites et les sources des études, consultez « Méthodes et références » ; les données de calcul sont conservées dans les métadonnées SVG.", "Полное описание методов, ограничений и источников исследований см. в разделе «Методы и цитирования»; входные данные расчёта сохранены в метаданных SVG.", "Consulte «Métodos y referencias» para ver los métodos completos, las limitaciones y las fuentes de los estudios; los datos de cálculo se conservan en los metadatos SVG.", "方法、限界、研究の出典の詳細は「方法と引用」を参照してください。計算への入力値は SVG メタデータに保持されます。", "Consulte “Métodos e referências” para ver os métodos completos, as limitações e as fontes dos estudos; os dados do cálculo são mantidos nos metadados SVG.", "Vollständige Methoden, Einschränkungen und Studienquellen finden Sie unter „Methoden & Zitate“; die Berechnungseingaben sind in den SVG-Metadaten gespeichert.", "Комплетан опис метода, ограничења и извора студија налази се у одељку „Методе и цитати“; улазни подаци за израчун сачувани су у метаподацима SVG-а.", "방법, 한계 및 연구 출처의 자세한 내용은 ‘방법 및 인용’을 확인하세요. 계산 입력값은 SVG 메타데이터에 보존됩니다."
  ],
  [
    "效应及 95% 置信区间", "Effect and 95% confidence interval", "Effet et intervalle de confiance à 95 %", "Эффект и 95%-й доверительный интервал", "Efecto e intervalo de confianza del 95 %", "効果と95%信頼区間", "Efeito e intervalo de confiança de 95%", "Effekt und 95%-Konfidenzintervall", "Ефекат и интервал поверења од 95%", "효과 및 95% 신뢰구간"
  ],
  [
    "Higgins–Thompson 95% 区间：I² {0}%；H={1}（{2}）。", "Higgins–Thompson 95% interval: I² {0}%; H={1} ({2}).", "Intervalle de Higgins–Thompson à 95 % : I² {0} % ; H={1} ({2}).", "95%-й интервал Higgins–Thompson: I² {0}%; H={1} ({2}).", "Intervalo de Higgins–Thompson del 95 %: I² {0} %; H={1} ({2}).", "Higgins–Thompson 95%区間：I² {0}%；H={1}（{2}）。", "Intervalo de Higgins–Thompson de 95%: I² {0}%; H={1} ({2}).", "Higgins–Thompson-95%-Intervall: I² {0} %; H={1} ({2}).", "Higgins–Thompson интервал од 95%: I² {0}%; H={1} ({2}).", "Higgins–Thompson 95% 구간: I² {0}%; H={1} ({2})."
  ],
  [
    "区间对照（显示尺度）", "Intervals (display scale)", "Comparaison des intervalles (échelle d’affichage)", "Интервалы (шкала отображения)", "Comparación de intervalos (escala mostrada)", "区間の比較（表示尺度）", "Comparação de intervalos (escala exibida)", "Intervalle (Darstellungsskala)", "Интервали (скала приказа)", "구간 비교(표시 척도)"
  ],
  [
    "区间：{0} 至 {1}", "Interval: {0} to {1}", "Intervalle : {0} à {1}", "Интервал: от {0} до {1}", "Intervalo: {0} a {1}", "区間：{0} ～ {1}", "Intervalo: {0} a {1}", "Intervall: {0} bis {1}", "Интервал: {0} до {1}", "구간: {0}~{1}"
  ],
  [
    "设为参考", "Set as reference", "Définir comme référence", "Задать как референс", "Establecer como referencia", "参照に設定", "Definir como referência", "Als Referenz festlegen", "Постави као референцу", "기준으로 설정"
  ],
  [
    "完整模型与区间结果", "Full model and interval results", "Résultats complets du modèle et des intervalles", "Полные результаты модели и интервалы", "Resultados completos del modelo y los intervalos", "モデルと区間の全結果", "Resultados completos do modelo e dos intervalos", "Vollständige Modell- und Intervallergebnisse", "Комплетни резултати модела и интервала", "모형 및 구간 결과 전체"
  ],
  [
    "原分析范围", "Original analysis scope", "Périmètre initial de l’analyse", "Исходный охват анализа", "Ámbito original del análisis", "元の解析範囲", "Escopo original da análise", "Ursprünglicher Analyseumfang", "Првобитни обим анализе", "원래 분석 범위"
  ],
  [
    "当前计算没有返回可用结果。", "The calculation did not return an available result.", "Le calcul n’a pas renvoyé de résultat exploitable.", "Расчёт не вернул доступного результата.", "El cálculo no devolvió un resultado disponible.", "計算から利用可能な結果が返されませんでした。", "O cálculo não retornou um resultado utilizável.", "Die Berechnung hat kein verfügbares Ergebnis geliefert.", "Израчун није дао доступан резултат.", "계산에서 사용 가능한 결과를 반환하지 않았습니다."
  ],
  [
    "保留修改并继续编辑",
    "Keep changes and continue editing"
  ],
  [
    "放弃修改并切换",
    "Discard changes and switch"
  ],
  [
    "尚有未应用的模型修改",
    "Unapplied model changes"
  ],
  [
    "切换任务将放弃这些修改。已经完成的运行不会因此被重算。",
    "Switching tasks discards these changes. Completed runs will not be recomputed."
  ],
  [
    "随机效应 · PM",
    "Random effects · PM"
  ],
  ["自然尺度", "Natural scale", "Échelle naturelle", "Естественная шкала", "Escala natural", "自然尺度", "Escala natural", "Natürliche Skala", "Природна скала", "자연 척도"],
  [
    "至", "to", "à", "до", "a", "～", "a", "bis", "до", "~"
  ],
  [
    "区间方法",
    "Interval method"
  ],
  [
    "REML τ² 轮廓似然区间",
    "REML profile likelihood interval for tau-squared"
  ],
  [
    "Harrer 等（2022）第 4 章；Borenstein 等（2021）第 11–12 章。", "Harrer et al. (2022), ch. 4; Borenstein et al. (2021), ch. 11–12", "Harrer et al. (2022), ch. 4; Borenstein et al. (2021), ch. 11–12", "Harrer и соавт. (2022), гл. 4; Borenstein и соавт. (2021), гл. 11–12.", "Harrer et al. (2022), ch. 4; Borenstein et al. (2021), ch. 11–12", "Harrer et al. (2022), ch. 4; Borenstein et al. (2021), ch. 11–12", "Harrer et al. (2022), ch. 4; Borenstein et al. (2021), ch. 11–12", "Harrer et al. (2022), Kap. 4; Borenstein et al. (2021), Kap. 11–12.", "Harrer и сар. (2022), погл. 4; Borenstein и сар. (2021), погл. 11–12.", "Harrer et al. (2022), ch. 4; Borenstein et al. (2021), ch. 11–12"
  ],
  [
    "I² 根据固定逆方差 Q 计算：Higgins 与 Thompson（2002），Statistics in Medicine，21：1539–1558。", "I² from fixed-effect Q with inverse sampling-variance weights: Higgins & Thompson (2002), Statistics in Medicine 21:1539–1558", "I² calculé à partir du Q du modèle à effet fixe, pondéré par l’inverse de la variance d’échantillonnage : Higgins et Thompson (2002), Statistics in Medicine 21:1539–1558.", "I² рассчитывается по Q модели с фиксированным эффектом и весами, обратными выборочным дисперсиям: Higgins и Thompson (2002), Statistics in Medicine 21:1539–1558.", "I² calculado a partir del Q del modelo de efectos fijos, ponderado por el inverso de la varianza de muestreo: Higgins y Thompson (2002), Statistics in Medicine 21:1539–1558.", "I² from fixed inverse-variance Q: Higgins & Thompson (2002), Statistics in Medicine 21:1539–1558", "I² calculado a partir do Q do modelo de efeitos fixos, ponderado pelo inverso da variância amostral: Higgins e Thompson (2002), Statistics in Medicine 21:1539–1558.", "I² wird aus Q eines Fixed-Effect-Modells mit inverser Varianzgewichtung berechnet: Higgins & Thompson (2002), Statistics in Medicine 21:1539–1558.", "I² се израчунава на основу Q модела са фиксним ефектом и тежинама обрнуто пропорционалним варијансама узорковања: Higgins & Thompson (2002), Statistics in Medicine 21:1539–1558.", "I² from fixed inverse-variance Q: Higgins & Thompson (2002), Statistics in Medicine 21:1539–1558"
  ],
  [
    "单组均值：Harrer 等（2022）第 3.2.1 节，第 59 页。", "one-group mean: Harrer et al. (2022), §3.2.1, p. 59", "Moyenne à un groupe : Harrer et al. (2022), §3.2.1, p. 59.", "Среднее для одной группы: Harrer и соавт. (2022), § 3.2.1, с. 59.", "Media de un grupo: Harrer et al. (2022), §3.2.1, p. 59.", "単群平均：Harrer ら（2022）、§3.2.1、p. 59。", "Média de um grupo: Harrer et al. (2022), §3.2.1, p. 59.", "Mittelwert einer Gruppe: Harrer et al. (2022), § 3.2.1, S. 59.", "Средња вредност једне групе: Harrer и сар. (2022), § 3.2.1, стр. 59.", "단일군 평균: Harrer 등(2022), §3.2.1, p. 59."
  ],
  [
    "单组 logit 比例（逆方差近似）：Harrer 等（2022）第 3.2.2、4.2.6 节，第 60–61、132–134 页。", "one-group logit proportion (inverse-variance approximation): Harrer et al. (2022), §§3.2.2 and 4.2.6, pp. 60–61, 132–134", "Proportion logit à un groupe (approximation par variance inverse) : Harrer et al. (2022), §§3.2.2 et 4.2.6, pp. 60–61, 132–134.", "Доля для одной группы на шкале logit (приближение обратной дисперсии): Harrer и соавт. (2022), §§ 3.2.2 и 4.2.6, с. 60–61 и 132–134.", "Proporción logit de un grupo (aproximación por varianza inversa): Harrer et al. (2022), §§3.2.2 y 4.2.6, pp. 60–61, 132–134.", "単群ロジット割合（逆分散近似）：Harrer ら（2022）、§§3.2.2、4.2.6、pp. 60–61、132–134。", "Proporção logit de um grupo (aproximação por variância inversa): Harrer et al. (2022), §§3.2.2 e 4.2.6, pp. 60–61, 132–134.", "Logit-Anteil einer Gruppe (Invers-Varianz-Näherung): Harrer et al. (2022), §§ 3.2.2 und 4.2.6, S. 60–61 und 132–134.", "Логит удео једне групе (апроксимација обрнуте варијансе): Harrer и сар. (2022), §§ 3.2.2 и 4.2.6, стр. 60–61 и 132–134.", "단일군 로짓 비율(역분산 근사): Harrer 등(2022), §§3.2.2, 4.2.6, pp. 60–61, 132–134."
  ],
  [
    "单组对数发生率：metafor escalc 文档，IRLN 指标；请核对人时单位。", "one-group log incidence rate: metafor escalc documentation, measure IRLN; verify person-time unit", "Taux d’incidence logarithmique à un groupe : documentation metafor escalc, mesure IRLN ; vérifiez l’unité de temps-personne.", "Логарифм частоты заболеваемости для одной группы: документация metafor escalc, показатель IRLN; проверьте единицу человеко-времени.", "Tasa de incidencia logarítmica de un grupo: documentación de metafor escalc, medida IRLN; verifique la unidad de persona-tiempo.", "単群の対数発生率：metafor escalc のドキュメント、指標 IRLN；人時間の単位を確認してください。", "Taxa de incidência logarítmica de um grupo: documentação do metafor escalc, medida IRLN; confira a unidade de pessoa-tempo.", "Logarithmische Inzidenzrate einer Gruppe: Dokumentation zu metafor escalc, Maß IRLN; prüfen Sie die Personenzeiteinheit.", "Логаритам стопе инциденције у једној групи: документација metafor escalc, мера IRLN; проверите јединицу особа-време.", "단일군 로그 발생률: metafor escalc 문서, IRLN 측정치; 인시 단위를 확인하세요."
  ],
  [
    "已报告的单组正态／Wald 区间换算为标准误：先将界限变换至保存的分析尺度，再将区间宽度除以对应置信水平下正态临界值的两倍。请核对 Cochrane Handbook 第 6 章第 6.3.1–6.3.2 节、原区间方法，并引用研究报告。", "Reported one-group normal/Wald CI to SE: transform limits to the saved analysis scale, then divide interval width by twice the normal critical value at the saved confidence level. Check Cochrane Handbook ch. 6, §§6.3.1–6.3.2; verify the source interval method and cite the report.", "Conversion d’un IC normal/Wald publié en erreur-type pour un groupe : transformez d’abord les bornes vers l’échelle d’analyse enregistrée, puis divisez la largeur de l’intervalle par deux fois la valeur critique normale correspondant au niveau de confiance enregistré. Consultez le Cochrane Handbook, ch. 6, §§6.3.1–6.3.2 ; vérifiez la méthode de l’intervalle source et citez le rapport.", "Для перевода опубликованного нормального/Wald-доверительного интервала для одной группы в стандартную ошибку сначала преобразуйте границы на сохранённую аналитическую шкалу, затем разделите ширину интервала на удвоенное нормальное критическое значение для сохранённого уровня доверия. Сверьтесь с Cochrane Handbook, гл. 6, §§ 6.3.1–6.3.2, исходным методом построения интервала и отчётом исследования.", "Conversión de un IC normal/Wald publicado a EE para un grupo: transforme primero los límites a la escala de análisis guardada y luego divida la amplitud del intervalo por dos veces el valor crítico normal correspondiente al nivel de confianza guardado. Consulte el Cochrane Handbook, cap. 6, §§6.3.1–6.3.2; verifique el método del intervalo fuente y cite el informe.", "報告された単群の正規／Wald 信頼区間から標準誤差への換算：限界値を保存された解析尺度に変換し、区間幅を保存された信頼水準に対応する正規臨界値の2倍で割ります。Cochrane Handbook 第6章 §§6.3.1–6.3.2 と原区間法を確認し、研究報告を引用してください。", "Conversão de um IC normal/Wald publicado em EP para um grupo: primeiro transforme os limites para a escala de análise armazenada; depois, divida a amplitude do intervalo por duas vezes o valor crítico normal correspondente ao nível de confiança armazenado. Consulte o Cochrane Handbook, cap. 6, §§6.3.1–6.3.2; confira o método do intervalo de origem e cite o relatório.", "Zur Umrechnung eines berichteten Normal-/Wald-Konfidenzintervalls für eine einzelne Gruppe in einen Standardfehler transformieren Sie zunächst die Intervallgrenzen auf die gespeicherte Analyseskala. Teilen Sie dann die Intervallbreite durch das Doppelte des Normalquantils für das gespeicherte Konfidenzniveau. Prüfen Sie Cochrane Handbook, Kap. 6, §§ 6.3.1–6.3.2, die ursprüngliche Methode zur Berechnung des Intervalls und den Studienbericht.", "Да бисте пријављени нормални/Wald интервал поверења за једну групу претворили у стандардну грешку, најпре трансформишите границе интервала на сачувану аналитичку скалу, а затим поделите ширину интервала са двоструком критичном нормалном вредношћу за сачувани ниво поверења. Проверите Cochrane Handbook, погл. 6, §§ 6.3.1–6.3.2, изворну методу за рачунање интервала и извештај студије.", "보고된 단일군 정규/Wald 신뢰구간을 표준오차로 환산: 경계값을 저장된 분석 척도로 변환한 뒤 구간 폭을 저장된 신뢰수준의 정규 임계값 2배로 나눕니다. Cochrane Handbook 제6장 §§6.3.1–6.3.2와 원래 구간 방법을 확인하고 연구 보고서를 인용하세요."
  ],
  [
    "单组原始尺度不确定性换算为 logit／log 标准误时采用一阶 delta 近似；请核对 Harrer 等（2022）第 3.2.2、3.3.3 节，并引用报告的尺度与来源。", "One-group raw uncertainty to logit/log SE uses a first-order delta approximation; check Harrer et al. (2022), §§3.2.2, 3.3.3, and cite the reported scale and source.", "La conversion de l’incertitude sur l’échelle brute d’un groupe en erreur-type logit/log utilise une approximation delta du premier ordre ; consultez Harrer et al. (2022), §§3.2.2 et 3.3.3, et citez l’échelle et la source rapportées.", "При переводе исходной неопределённости для одной группы в SE на шкале logit/log используется дельта-аппроксимация первого порядка. Сверьтесь с Harrer и соавт. (2022), §§ 3.2.2 и 3.3.3, и укажите в ссылках шкалу и источник, приведённые в отчёте.", "La conversión de la incertidumbre en escala bruta de un grupo a un EE logit/log usa una aproximación delta de primer orden; consulte Harrer et al. (2022), §§3.2.2 y 3.3.3, y cite la escala y la fuente informadas.", "単群の生尺度の不確実性をロジット／対数尺度の標準誤差に換算する際は、1次の delta 近似を用います。Harrer ら（2022）§§3.2.2、3.3.3 を確認し、報告された尺度と出典を引用してください。", "A conversão da incerteza na escala bruta de um grupo para EP logit/log usa uma aproximação delta de primeira ordem; consulte Harrer et al. (2022), §§3.2.2 e 3.3.3, e cite a escala e a fonte relatadas.", "Bei der Umrechnung der Rohunsicherheit einer einzelnen Gruppe in einen Logit-/Log-SE wird eine Delta-Näherung erster Ordnung verwendet. Prüfen Sie Harrer et al. (2022), §§ 3.2.2 und 3.3.3, und zitieren Sie die berichtete Skala und Quelle.", "При претварању изворне неизвесности за једну групу у SE на logit/лог скали користи се делта апроксимација првог реда. Проверите Harrer и сар. (2022), §§ 3.2.2 и 3.3.3, и наведите скалу и извор из извештаја.", "단일군 원척도 불확실성을 로짓/로그 척도 표준오차로 환산할 때 1차 델타 근사를 사용합니다. Harrer 등(2022) §§3.2.2, 3.3.3을 확인하고 보고된 척도와 출처를 인용하세요."
  ],
  [
    "Glass Δ：以对照组标准差为分母，不作校正；metafor 的 SMD1、correct=FALSE、vtype=LS。请核对 Harrer 等（2022）第 4.2.2 节，第 112–114 页，并引用方法及研究报告。", "Glass delta: control-arm SD, uncorrected; metafor SMD1, correct=FALSE, vtype=LS. Check Harrer et al. (2022), §4.2.2, pp. 112–114, and cite the method and study reports.", "Glass Δ : écart-type du groupe témoin comme dénominateur, sans correction ; metafor SMD1, correct=FALSE, vtype=LS. Consultez Harrer et al. (2022), §4.2.2, pp. 112–114, et citez la méthode et les rapports d’étude.", "Glass Δ: в знаменателе используется SD контрольной группы без поправки; metafor SMD1, correct=FALSE, vtype=LS. Сверьтесь с Harrer и соавт. (2022), § 4.2.2, с. 112–114, и укажите в ссылках метод и отчёты исследований.", "Glass Δ: desviación estándar del grupo de control como denominador, sin corrección; metafor SMD1, correct=FALSE, vtype=LS. Consulte Harrer et al. (2022), §4.2.2, pp. 112–114, y cite el método y los informes de los estudios.", "Glass Δ：対照群の標準偏差を使用し、補正なし。metafor の SMD1、correct=FALSE、vtype=LS。Harrer ら（2022）§4.2.2、pp. 112–114 を確認し、方法と研究報告を引用してください。", "Glass Δ: desvio padrão do grupo controle como denominador, sem correção; metafor SMD1, correct=FALSE, vtype=LS. Consulte Harrer et al. (2022), §4.2.2, pp. 112–114, e cite o método e os relatórios dos estudos.", "Glass Δ: Die SD der Kontrollgruppe wird als Nenner verwendet, ohne Korrektur; metafor SMD1, correct=FALSE, vtype=LS. Prüfen Sie Harrer et al. (2022), § 4.2.2, S. 112–114, und zitieren Sie Methode und Studienberichte.", "Glass Δ: у имениоцу се користи SD контролне групе, без корекције; metafor SMD1, correct=FALSE, vtype=LS. Проверите Harrer и сар. (2022), § 4.2.2, стр. 112–114, и цитирајте методу и извештаје студија.", "Glass Δ: 대조군 표준편차 사용, 보정 없음. metafor SMD1, correct=FALSE, vtype=LS. Harrer 등(2022) §4.2.2, pp. 112–114를 확인하고 방법 및 연구 보고서를 인용하세요."
  ],
  [
    "已报告的 Glass Δ：使用对照组标准差及来源报告的标准误。请核对原报告的校正与方差方法、Harrer 等（2022）第 4.2.2 节，第 112–114 页，并引用来源。", "Reported Glass delta: control-arm SD with source-reported SE. Verify the report’s correction and variance method; check Harrer et al. (2022), §4.2.2, pp. 112–114, and cite the source.", "Glass Δ rapporté : écart-type du groupe témoin et erreur-type indiquée dans le rapport source. Vérifiez la correction et la méthode de variance du rapport ; consultez Harrer et al. (2022), §4.2.2, pp. 112–114, et citez la source.", "Опубликованное значение Glass Δ: SD контрольной группы и SE из исходного отчёта. Проверьте, какие поправка и метод расчёта дисперсии использованы в отчёте, а также Harrer и соавт. (2022), § 4.2.2, с. 112–114; укажите источник в ссылках.", "Glass Δ informado: desviación estándar del grupo de control y EE indicado en el informe fuente. Verifique la corrección y el método de varianza del informe; consulte Harrer et al. (2022), §4.2.2, pp. 112–114, y cite la fuente.", "報告済みの Glass Δ：対照群の標準偏差と、出典で報告された標準誤差を使用します。原報告の補正法と分散法を確認し、Harrer ら（2022）§4.2.2、pp. 112–114 を参照して出典を引用してください。", "Glass Δ relatado: desvio padrão do grupo controle e EP informado no relatório de origem. Confira a correção e o método de variância do relatório; consulte Harrer et al. (2022), §4.2.2, pp. 112–114, e cite a fonte.", "Berichtetes Glass Δ: SD der Kontrollgruppe und im Quellenbericht angegebener SE. Prüfen Sie die Korrektur- und Varianzmethode im Bericht sowie Harrer et al. (2022), § 4.2.2, S. 112–114, und zitieren Sie die Quelle.", "Пријављени Glass Δ: SD контролне групе и SE наведена у изворном извештају. Проверите корекцију и методу варијансе из извештаја, као и Harrer и сар. (2022), § 4.2.2, стр. 112–114, и наведите извор.", "보고된 Glass Δ: 대조군 표준편차와 출처에 보고된 표준오차를 사용합니다. 원 보고서의 보정 및 분산 방법을 확인하고 Harrer 등(2022) §4.2.2, pp. 112–114를 참고하여 출처를 인용하세요."
  ],
  [
    "Hedges g：合并标准差及小样本校正。人工录入的效应与标准误仍须核对；确认适用后引用 Hedges（1981），DOI 10.3102/10769986006002107。", "Hedges g: pooled SD with small-sample correction. Verify manually reported effects and SEs; cite Hedges (1981), DOI 10.3102/10769986006002107, when confirmed.", "Hedges g : écart-type combiné et correction pour petit échantillon. Vérifiez les effets et erreurs-types saisis manuellement ; si la méthode est applicable, citez Hedges (1981), DOI 10.3102/10769986006002107.", "Hedges g: объединённое SD с поправкой на малую выборку. Введённые вручную эффекты и SE всё равно необходимо проверить; после подтверждения укажите Hedges (1981), DOI 10.3102/10769986006002107.", "Hedges g: desviación estándar combinada y corrección para muestras pequeñas. Verifique los efectos y EE introducidos manualmente; si corresponde, cite Hedges (1981), DOI 10.3102/10769986006002107.", "Hedges g：プール標準偏差と小標本補正を使用します。手入力した効果量と標準誤差を確認してください。適用を確認できた場合は Hedges（1981）、DOI 10.3102/10769986006002107 を引用してください。", "Hedges g: desvio padrão combinado e correção para amostras pequenas. Confira os efeitos e EP inseridos manualmente; se for aplicável, cite Hedges (1981), DOI 10.3102/10769986006002107.", "Hedges g: gepoolte SD mit Korrektur für kleine Stichproben. Manuell eingetragene Effekte und SE müssen weiterhin geprüft werden; zitieren Sie nach Bestätigung Hedges (1981), DOI 10.3102/10769986006002107.", "Hedges g: обједињени SD са корекцијом за мале узорке. Ручно унети ефекти и SE и даље морају да се провере; након потврде цитирајте Hedges (1981), DOI 10.3102/10769986006002107.", "Hedges g: 통합 표준편차와 소표본 보정을 사용합니다. 직접 입력한 효과와 표준오차를 확인하세요. 적용이 확인되면 Hedges(1981), DOI 10.3102/10769986006002107을 인용하세요."
  ],
  [
    "单组后测减前测变化：Borenstein 等（2021）第 4 章，第 28–29 页；metafor escalc 的 SMCR／SMCRH／SMCC。请按保存的 variance_method 引用 Becker（1988）、Bonett（2008）或 Gibbons 等（1993）；SMCR 方差遵循 metafor 而非书中公式 4.28。不得解释为有对照的处理效应。", "One-group post−pre change: Borenstein et al. (2021), ch. 4, pp. 28–29; metafor escalc SMCR/SMCRH/SMCC. Cite the saved variance_method (Becker 1988, Bonett 2008 or Gibbons et al. 1993); the SMCR variance follows metafor rather than book equation 4.28. No controlled treatment-effect interpretation.", "Variation pré-post à un groupe : Borenstein et al. (2021), ch. 4, pp. 28–29 ; metafor escalc SMCR/SMCRH/SMCC. Citez la variance_method enregistrée (Becker 1988, Bonett 2008 ou Gibbons et al. 1993) ; la variance SMCR suit metafor, et non l’équation 4.28 du livre. Ne l’interprétez pas comme un effet de traitement contrôlé.", "Изменение после/до в одной группе: Borenstein и соавт. (2021), гл. 4, с. 28–29; metafor escalc SMCR/SMCRH/SMCC. В зависимости от сохранённого variance_method укажите Becker (1988), Bonett (2008) или Gibbons и соавт. (1993); дисперсия SMCR соответствует реализации metafor, а не формуле 4.28 из книги. Не интерпретируйте результат как контролируемый эффект лечения.", "Cambio post−pre de un grupo: Borenstein et al. (2021), cap. 4, pp. 28–29; metafor escalc SMCR/SMCRH/SMCC. Cite la variance_method guardada (Becker 1988, Bonett 2008 o Gibbons et al. 1993); la varianza SMCR sigue metafor, no la ecuación 4.28 del libro. No lo interprete como un efecto de tratamiento controlado.", "単群の事後−事前変化：Borenstein ら（2021）第4章、pp. 28–29；metafor escalc の SMCR／SMCRH／SMCC。保存された variance_method に応じて Becker（1988）、Bonett（2008）、または Gibbons ら（1993）を引用してください。SMCR の分散は書籍の式4.28ではなく metafor に従います。対照群のある治療効果として解釈しないでください。", "Mudança pós−pré de um grupo: Borenstein et al. (2021), cap. 4, pp. 28–29; metafor escalc SMCR/SMCRH/SMCC. Cite a variance_method armazenada (Becker 1988, Bonett 2008 ou Gibbons et al. 1993); a variância SMCR segue o metafor, não a equação 4.28 do livro. Não interprete como efeito de tratamento controlado.", "Ein-Gruppen-Veränderung als Post-Messung minus Prä-Messung: Borenstein et al. (2021), Kap. 4, S. 28–29; metafor escalc SMCR/SMCRH/SMCC. Zitieren Sie entsprechend dem gespeicherten variance_method Becker (1988), Bonett (2008) oder Gibbons et al. (1993); die SMCR-Varianz folgt metafor und nicht Gl. 4.28 des Buches. Nicht als kontrollierter Behandlungseffekt interpretieren.", "Промена од мерења пре до мерења после у једној групи: Borenstein и сар. (2021), погл. 4, стр. 28–29; metafor escalc SMCR/SMCRH/SMCC. Према сачуваном variance_method, цитирајте Becker (1988), Bonett (2008) или Gibbons и сар. (1993); варијанса SMCR прати metafor, а не формулу 4.28 из књиге. Не тумачите резултат као контролисани ефекат лечења.", "단일군 사후−사전 변화: Borenstein 등(2021) 제4장, pp. 28–29; metafor escalc의 SMCR/SMCRH/SMCC. 저장된 variance_method에 따라 Becker(1988), Bonett(2008) 또는 Gibbons 등(1993)을 인용하세요. SMCR 분산은 책의 식 4.28이 아니라 metafor를 따릅니다. 대조군이 있는 치료 효과로 해석하지 마세요."
  ],
  [
    "未校正的对数均值比：Hedges 等（1999），DOI 10.1890/0012-9658(1999)080[1150:TMAORR]2.0.CO;2；Borenstein 等（2021）第 4 章，第 30–31 页。请核对原文并引用实际方法。", "Uncorrected log ratio of means: Hedges et al. (1999), DOI 10.1890/0012-9658(1999)080[1150:TMAORR]2.0.CO;2; Borenstein et al. (2021), ch. 4, pp. 30–31. Verify the original sources and cite the method used.", "Rapport logarithmique des moyennes non corrigé : Hedges et al. (1999), DOI 10.1890/0012-9658(1999)080[1150:TMAORR]2.0.CO;2 ; Borenstein et al. (2021), ch. 4, pp. 30–31. Vérifiez les sources originales et citez la méthode utilisée.", "Некорректированное логарифмическое отношение средних: Hedges и соавт. (1999), DOI 10.1890/0012-9658(1999)080[1150:TMAORR]2.0.CO;2; Borenstein и соавт. (2021), гл. 4, с. 30–31. Сверьтесь с первоисточниками и укажите в ссылках фактически использованный метод.", "Razón logarítmica de medias sin corregir: Hedges et al. (1999), DOI 10.1890/0012-9658(1999)080[1150:TMAORR]2.0.CO;2; Borenstein et al. (2021), cap. 4, pp. 30–31. Verifique las fuentes originales y cite el método utilizado.", "未補正の対数平均比：Hedges ら（1999）、DOI 10.1890/0012-9658(1999)080[1150:TMAORR]2.0.CO;2；Borenstein ら（2021）第4章、pp. 30–31。原典を確認し、実際に使用した方法を引用してください。", "Razão logarítmica de médias não corrigida: Hedges et al. (1999), DOI 10.1890/0012-9658(1999)080[1150:TMAORR]2.0.CO;2; Borenstein et al. (2021), cap. 4, pp. 30–31. Confira as fontes originais e cite o método utilizado.", "Unkorrigiertes logarithmisches Mittelwertverhältnis: Hedges et al. (1999), DOI 10.1890/0012-9658(1999)080[1150:TMAORR]2.0.CO;2; Borenstein et al. (2021), Kap. 4, S. 30–31. Prüfen Sie die Originalquellen und zitieren Sie die tatsächlich verwendete Methode.", "Некориговани логаритам односа средина: Hedges и сар. (1999), DOI 10.1890/0012-9658(1999)080[1150:TMAORR]2.0.CO;2; Borenstein и сар. (2021), погл. 4, стр. 30–31. Проверите изворне радове и цитирајте стварно коришћену методу.", "보정하지 않은 로그 평균비: Hedges 등(1999), DOI 10.1890/0012-9658(1999)080[1150:TMAORR]2.0.CO;2; Borenstein 등(2021) 제4장, pp. 30–31. 원문을 확인하고 실제 사용한 방법을 인용하세요."
  ],
  [
    "配对二分类结局：Curtin 等（2002），DOI 10.1002/sim.1206。请将配对估计与平行组估计分开，引用前核对原文。", "Paired binary outcomes: Curtin et al. (2002), DOI 10.1002/sim.1206. Keep paired and parallel estimates separate; verify the original source before citing.", "Critères binaires appariés : Curtin et al. (2002), DOI 10.1002/sim.1206. Distinguez les estimations appariées de celles des groupes parallèles et vérifiez la source originale avant de la citer.", "Парные бинарные исходы: Curtin и соавт. (2002), DOI 10.1002/sim.1206. Не объединяйте парные оценки с оценками для параллельных групп; перед цитированием сверьтесь с первоисточником.", "Desenlaces binarios pareados: Curtin et al. (2002), DOI 10.1002/sim.1206. Mantenga separadas las estimaciones pareadas y las de grupos paralelos, y verifique la fuente original antes de citarla.", "対応のある二値アウトカム：Curtin ら（2002）、DOI 10.1002/sim.1206。対応デザインの推定値は並行群の推定値と分け、引用前に原典を確認してください。", "Desfechos binários pareados: Curtin et al. (2002), DOI 10.1002/sim.1206. Mantenha as estimativas pareadas separadas das de grupos paralelos e confira a fonte original antes de citá-la.", "Gepaarte binäre Endpunkte: Curtin et al. (2002), DOI 10.1002/sim.1206. Gepaarte und Parallelgruppen-Schätzungen getrennt halten und vor dem Zitieren die Originalquelle prüfen.", "Упарени бинарни исходи: Curtin и сар. (2002), DOI 10.1002/sim.1206. Одвојте упарене процене од процена за паралелне групе и проверите изворни рад пре цитирања.", "대응 이분형 결과: Curtin 등(2002), DOI 10.1002/sim.1206. 대응 설계 추정치와 평행군 추정치를 분리하고 인용 전에 원문을 확인하세요."
  ],
  [
    "配对风险差的区间限制：Fagerland 等（2014），DOI 10.1002/sim.6148；该来源建议采用得分区间而非 Wald 区间。", "Paired risk difference interval caveat: Fagerland et al. (2014), DOI 10.1002/sim.6148; score-based intervals are recommended over Wald intervals.", "Limite pour l’intervalle de différence de risques appariée : Fagerland et al. (2014), DOI 10.1002/sim.6148 ; cette source recommande un intervalle score plutôt qu’un intervalle de Wald.", "Оговорка об интервале для парной разности рисков: Fagerland и соавт. (2014), DOI 10.1002/sim.6148; в этой работе вместо интервалов Wald рекомендуется использовать score-интервалы.", "Precaución sobre el intervalo de la diferencia de riesgos pareada: Fagerland et al. (2014), DOI 10.1002/sim.6148; la fuente recomienda un intervalo de puntuación en lugar de uno de Wald.", "対応のあるリスク差の区間に関する注意：Fagerland ら（2014）、DOI 10.1002/sim.6148。この出典は Wald 区間ではなくスコア区間を推奨しています。", "Ressalva sobre o intervalo da diferença de riscos pareada: Fagerland et al. (2014), DOI 10.1002/sim.6148; a fonte recomenda um intervalo baseado em escore em vez de um intervalo de Wald.", "Hinweis zum Intervall für gepaarte Risikodifferenzen: Fagerland et al. (2014), DOI 10.1002/sim.6148; diese Quelle empfiehlt Score-Intervalle statt Wald-Intervallen.", "Напомена о интервалу за упарену разлику ризика: Fagerland и сар. (2014), DOI 10.1002/sim.6148; овај извор препоручује score интервале уместо Wald интервала.", "대응 위험차 구간에 관한 주의사항: Fagerland 등(2014), DOI 10.1002/sim.6148. 이 출처는 Wald 구간 대신 점수 구간을 권장합니다."
  ],
  [
    "二分类 phi 系数及依赖边际分布的标准误：Bonett（2021），Statistical Methods for Psychologists，第 3 卷，第 3.4 节，第 79–82 页。请核对并引用原文。", "Binary phi coefficient and marginal-dependent SE: Bonett (2021), Statistical Methods for Psychologists, vol. 3, §3.4, pp. 79–82. Verify and cite the original text.", "Coefficient phi binaire et erreur-type dépendant des marges : Bonett (2021), Statistical Methods for Psychologists, vol. 3, §3.4, pp. 79–82. Vérifiez et citez le texte original.", "Бинарный коэффициент φ и SE, зависящая от маргинальных распределений: Bonett (2021), Statistical Methods for Psychologists, т. 3, § 3.4, с. 79–82. Сверьтесь с первоисточником и укажите ссылку.", "Coeficiente phi binario y EE dependiente de los marginales: Bonett (2021), Statistical Methods for Psychologists, vol. 3, §3.4, pp. 79–82. Verifique y cite el texto original.", "二値 phi 係数と周辺割合に依存する標準誤差：Bonett（2021）, Statistical Methods for Psychologists, vol. 3, §3.4, pp. 79–82。原文を確認し、引用してください。", "Coeficiente phi binário e EP dependente das margens: Bonett (2021), Statistical Methods for Psychologists, vol. 3, §3.4, pp. 79–82. Confira e cite o texto original.", "Binärer Phi-Koeffizient und von den Randverteilungen abhängiger SE: Bonett (2021), Statistical Methods for Psychologists, Bd. 3, § 3.4, S. 79–82. Prüfen und zitieren Sie die Originalquelle.", "Бинарни пхи коефицијент и SE која зависи од маргиналних расподела: Bonett (2021), Statistical Methods for Psychologists, том 3, § 3.4, стр. 79–82. Проверите и цитирајте изворни текст.", "이분형 phi 계수와 주변 비율에 의존하는 표준오차: Bonett(2021), Statistical Methods for Psychologists, vol. 3, §3.4, pp. 79–82. 원문을 확인하고 인용하세요."
  ],
  [
    "近似四分相关：Bonett 与 Price（2005），DOI 10.3102/10769986030002213。请核对并引用原方法。", "Approximate tetrachoric correlation: Bonett & Price (2005), DOI 10.3102/10769986030002213. Verify and cite the original method.", "Corrélation tétrachorique approximative : Bonett et Price (2005), DOI 10.3102/10769986030002213. Vérifiez et citez la méthode originale.", "Приближенная тетрахорическая корреляция: Bonett и Price (2005), DOI 10.3102/10769986030002213. Сверьтесь с оригинальным описанием метода и укажите ссылку.", "Correlación tetracórica aproximada: Bonett y Price (2005), DOI 10.3102/10769986030002213. Verifique y cite el método original.", "近似四分相関：Bonett と Price（2005）、DOI 10.3102/10769986030002213。原法を確認し、引用してください。", "Correlação tetracórica aproximada: Bonett e Price (2005), DOI 10.3102/10769986030002213. Confira e cite o método original.", "Näherungsweise tetrachorische Korrelation: Bonett & Price (2005), DOI 10.3102/10769986030002213. Prüfen und zitieren Sie die ursprüngliche Methode.", "Приближна тетрахорична корелација: Bonett & Price (2005), DOI 10.3102/10769986030002213. Проверите и цитирајте изворну методу.", "근사 사분상관: Bonett와 Price(2005), DOI 10.3102/10769986030002213. 원래 방법을 확인하고 인용하세요."
  ],
  [
    "DerSimonian 与 Laird（1986），DOI 10.1016/0197-2456(86)90046-2。",
    "DerSimonian & Laird (1986), DOI 10.1016/0197-2456(86)90046-2",
    "DerSimonian & Laird (1986), DOI 10.1016/0197-2456(86)90046-2",
    "DerSimonian & Laird (1986), DOI 10.1016/0197-2456(86)90046-2",
    "DerSimonian & Laird (1986), DOI 10.1016/0197-2456(86)90046-2",
    "DerSimonian & Laird (1986)、DOI 10.1016/0197-2456(86)90046-2。",
    "DerSimonian & Laird (1986), DOI 10.1016/0197-2456(86)90046-2",
    "DerSimonian & Laird (1986), DOI 10.1016/0197-2456(86)90046-2",
    "DerSimonian & Laird (1986), DOI 10.1016/0197-2456(86)90046-2",
    "DerSimonian & Laird (1986), DOI 10.1016/0197-2456(86)90046-2"
  ],
  [
    "Paule 与 Mandel（1982），J. Res. Natl. Bur. Stand.，87：377–385。",
    "Paule & Mandel (1982), J. Res. Natl. Bur. Stand. 87:377–385",
    "Paule & Mandel (1982), J. Res. Natl. Bur. Stand. 87:377–385",
    "Paule & Mandel (1982), J. Res. Natl. Bur. Stand. 87:377–385",
    "Paule & Mandel (1982), J. Res. Natl. Bur. Stand. 87:377–385",
    "Paule & Mandel (1982)、J. Res. Natl. Bur. Stand. 87:377–385。",
    "Paule & Mandel (1982), J. Res. Natl. Bur. Stand. 87:377–385",
    "Paule & Mandel (1982), J. Res. Natl. Bur. Stand. 87:377–385",
    "Paule & Mandel (1982), J. Res. Natl. Bur. Stand. 87:377–385",
    "Paule & Mandel (1982), J. Res. Natl. Bur. Stand. 87:377–385"
  ],
  [
    "REML 异质性估计：Harrer 等（2022）第 4.1.2.1 节，第 102–103 页；metafor rma.uni；Cochrane Handbook 第 10 章。请核对原始方法。", "REML heterogeneity estimator: Harrer et al. (2022), §4.1.2.1, pp. 102–103; metafor rma.uni; Cochrane Handbook ch. 10; verify the original method text", "Estimateur REML de l’hétérogénéité : Harrer et al. (2022), §4.1.2.1, pp. 102–103 ; metafor rma.uni ; Cochrane Handbook, ch. 10. Vérifiez le texte méthodologique original.", "Оценка гетерогенности REML: Harrer и соавт. (2022), § 4.1.2.1, с. 102–103; metafor rma.uni; Cochrane Handbook, гл. 10. Сверьтесь с исходным описанием метода.", "Estimador REML de heterogeneidad: Harrer et al. (2022), §4.1.2.1, pp. 102–103; metafor rma.uni; Cochrane Handbook, cap. 10. Verifique el texto metodológico original.", "REML 異質性推定量：Harrer ら（2022）§4.1.2.1、pp. 102–103；metafor rma.uni；Cochrane Handbook 第10章。原法を確認してください。", "Estimador REML da heterogeneidade: Harrer et al. (2022), §4.1.2.1, pp. 102–103; metafor rma.uni; Cochrane Handbook, cap. 10. Confira o texto metodológico original.", "REML-Schätzer der Heterogenität: Harrer et al. (2022), § 4.1.2.1, S. 102–103; metafor rma.uni; Cochrane Handbook, Kap. 10. Prüfen Sie die ursprüngliche Methodenbeschreibung.", "REML процена хетерогености: Harrer и сар. (2022), § 4.1.2.1, стр. 102–103; metafor rma.uni; Cochrane Handbook, погл. 10. Проверите изворни опис методе.", "REML 이질성 추정량: Harrer 등(2022) §4.1.2.1, pp. 102–103; metafor rma.uni; Cochrane Handbook 제10장. 원래 방법을 확인하세요."
  ],
  [
    "修正 HKSJ：Harrer 等（2022）第 4 章；Knapp 与 Hartung（2003），DOI 10.1002/sim.1482。", "modified HKSJ: Harrer et al. (2022), ch. 4; Knapp & Hartung (2003), DOI 10.1002/sim.1482", "HKSJ modifié : Harrer et al. (2022), ch. 4 ; Knapp et Hartung (2003), DOI 10.1002/sim.1482.", "Модифицированный HKSJ: Harrer и соавт. (2022), гл. 4; Knapp и Hartung (2003), DOI 10.1002/sim.1482.", "HKSJ modificado: Harrer et al. (2022), cap. 4; Knapp y Hartung (2003), DOI 10.1002/sim.1482.", "修正 HKSJ：Harrer ら（2022）第4章；Knapp と Hartung（2003）、DOI 10.1002/sim.1482。", "HKSJ modificado: Harrer et al. (2022), cap. 4; Knapp e Hartung (2003), DOI 10.1002/sim.1482.", "Modifiziertes HKSJ: Harrer et al. (2022), Kap. 4; Knapp & Hartung (2003), DOI 10.1002/sim.1482.", "Модификовани HKSJ: Harrer и сар. (2022), погл. 4; Кнапп & Хартунг (2003), DOI 10.1002/sim.1482.", "수정 HKSJ: Harrer 등(2022) 제4장; Knapp과 Hartung(2003), DOI 10.1002/sim.1482."
  ],
  [
    "预测区间：Borenstein 等（2021）第 17 章。", "prediction interval: Borenstein et al. (2021), ch. 17", "Intervalle de prédiction : Borenstein et al. (2021), ch. 17.", "Предиктивный интервал: Borenstein и соавт. (2021), гл. 17.", "Intervalo de predicción: Borenstein et al. (2021), cap. 17.", "予測区間：Borenstein ら（2021）第17章。", "Intervalo de predição: Borenstein et al. (2021), cap. 17.", "Prädiktionsintervall: Borenstein et al. (2021), Kap. 17.", "Предикциони интервал: Borenstein и сар. (2021), погл. 17.", "예측 구간: Borenstein 등(2021) 제17장."
  ],
  [
    "上限不可用", "Upper bound unavailable", "Borne supérieure indisponible", "Верхняя граница недоступна", "Límite superior no disponible", "上限を取得できません", "Limite superior indisponível", "Obere Grenze nicht verfügbar", "Горња граница није доступна", "상한을 구할 수 없음"
  ],
  [
    "REML τ²：{0}；95% 轮廓区间：[{1}, {2}]；方差尺度：{3}。", "REML τ²: {0}; 95% profile interval: [{1}, {2}]; variance scale: {3}.", "REML τ² : {0} ; intervalle de profil à 95 % : [{1}, {2}] ; échelle de variance : {3}.", "REML τ²: {0}; 95%-й профильный интервал: [{1}, {2}]; шкала дисперсии: {3}.", "REML τ²: {0}; intervalo de perfil del 95 %: [{1}, {2}]; escala de varianza: {3}.", "REML τ²：{0}；95%プロファイル区間：[{1}, {2}]；分散尺度：{3}。", "REML τ²: {0}; intervalo de perfil de 95%: [{1}, {2}]; escala de variância: {3}.", "REML τ²: {0}; 95%-Profilintervall: [{1}, {2}]; Varianzskala: {3}.", "REML τ²: {0}; 95% профилни интервал: [{1}, {2}]; скала варијансе: {3}.", "REML τ²: {0}; 95% 프로파일 구간: [{1}, {2}]; 분산 척도: {3}."
  ],
  [
    "{0} 项独立研究。", "{0} independent studies.", "{0} études indépendantes.", "{0} независимых исследований.", "{0} estudios independientes.", "独立した研究 {0} 件。", "{0} estudos independentes.", "{0} unabhängige Studien.", "{0} независних студија.", "독립 연구 {0}건."
  ],
  [
    "请引用原始轮廓似然方法及研究报告。", "Cite the original profile likelihood method and study reports.", "Citez la méthode originale de vraisemblance profilée et les rapports d’étude.", "Укажите в ссылках исходный метод профильного правдоподобия и отчёты исследований.", "Cite el método original de verosimilitud perfilada y los informes de los estudios.", "プロファイル尤度法の原典と研究報告を引用してください。", "Cite o método original de verossimilhança perfilada e os relatórios dos estudos.", "Zitieren Sie die ursprüngliche Profil-Likelihood-Methode und die Studienberichte.", "Цитирајте изворну методу профилне веродостојности и извештаје студија.", "프로파일 우도 방법의 원문과 연구 보고서를 인용하세요."
  ],
  [
    "区间上限未收敛，不得将其报告为有限界限。", "The upper interval limit did not converge; do not report it as finite.", "La borne supérieure de l’intervalle n’a pas convergé ; ne la présentez pas comme une limite finie.", "Верхняя граница интервала не сошлась; не указывайте её как конечную.", "El límite superior del intervalo no convergió; no lo informe como un límite finito.", "区間上限が収束しませんでした。有限の上限として報告しないでください。", "O limite superior do intervalo não convergiu; não o relate como limite finito.", "Die obere Intervallgrenze ist nicht konvergiert; sie darf nicht als endlich angegeben werden.", "Горња граница интервала није конвергирала; не приказујте је као коначну.", "구간 상한이 수렴하지 않았습니다. 유한한 상한으로 보고하지 마세요."
  ],
  [
    "正在计算 τ² 轮廓区间…已等待 {0} 秒。", "Calculating the τ² profile interval… {0} seconds elapsed.", "Calcul de l’intervalle profilé de τ²… {0} secondes écoulées.", "Расчёт профильного интервала для τ²… прошло {0} с.", "Calculando el intervalo de perfil de τ²… han transcurrido {0} s.", "τ² プロファイル区間を計算中… {0} 秒経過。", "Calculando o intervalo de perfil de τ²… {0} s decorridos.", "τ²-Profilintervall wird berechnet… {0} Sekunden vergangen.", "Израчунавање профилног интервала за τ²… прошло је {0} с.", "τ² 프로파일 구간 계산 중… {0}초 경과."
  ],
  [
    "分析未完成，请查看错误详情。", "The analysis did not complete. Review the error details.", "L’analyse n’a pas abouti. Consultez les détails de l’erreur.", "Анализ не завершён. Просмотрите подробности ошибки.", "El análisis no se completó. Consulte los detalles del error.", "解析が完了しませんでした。エラーの詳細を確認してください。", "A análise não foi concluída. Consulte os detalhes do erro.", "Die Analyse wurde nicht abgeschlossen. Prüfen Sie die Fehlerdetails.", "Анализа није завршена. Погледајте детаље грешке.", "분석이 완료되지 않았습니다. 오류 세부정보를 확인하세요."
  ],
  [
    "固定模型；τ² 设为 0", "Fixed model; τ² set to 0", "Modèle fixe ; τ² fixé à 0", "Модель с фиксированным эффектом; τ² задано равным 0", "Modelo fijo; τ² fijada en 0", "固定効果モデル；τ² は 0 に設定", "Modelo fixo; τ² definido como 0", "Fixed-Effect-Modell; τ² auf 0 gesetzt", "Модел фиксног ефекта; τ² је постављено на 0", "고정효과 모형; τ²를 0으로 설정"
  ],
  [
    "{0} 项研究 · {1} · {2} · {3} 分析尺度", "{0} studies · {1} · {2} · {3} analysis scale", "{0} études · {1} · {2} · échelle d’analyse {3}", "{0} исследований · {1} · {2} · аналитическая шкала {3}", "{0} estudios · {1} · {2} · escala de análisis {3}", "研究 {0} 件 · {1} · {2} · {3} 解析尺度", "{0} estudos · {1} · {2} · escala de análise {3}", "{0} Studien · {1} · {2} · Analyseskala {3}", "{0} студија · {1} · {2} · аналитичка скала {3}", "연구 {0}건 · {1} · {2} · {3} 분석 척도"
  ],
  [
    "删除后合并效应", "Leave-one-out pooled effect", "Effet combiné en retirant une étude à la fois", "Объединённый эффект с исключением по одному исследованию", "Efecto combinado tras excluir un estudio cada vez", "1件除外法による統合効果", "Efeito combinado após excluir um estudo por vez", "Gepoolter Effekt nach Ausschluss jeweils einer Studie", "Обједињени ефекат након изостављања по једне студије", "1건씩 제외했을 때 통합 효과"
  ],
  [
    "删除后 τ²（{0}；{1} 方差尺度）", "Leave-one-out τ² ({0}; {1} variance scale)", "τ² après exclusion d’une étude ({0} ; échelle de variance {1})", "τ² после исключения исследования ({0}; шкала дисперсии {1})", "τ² al excluir un estudio ({0}; escala de varianza {1})", "1件除外法による τ²（{0}；{1} 分散尺度）", "τ² após excluir um estudo ({0}; escala de variância {1})", "τ² nach Ausschluss der Studie ({0}; Varianzskala {1})", "τ² након изостављања студије ({0}; скала варијансе {1})", "1건씩 제외했을 때의 τ²({0}; {1} 분산 척도)"
  ],
  [
    "标准化残差", "Standardized residual", "Résidu standardisé", "Стандартизованный остаток", "Residuo estandarizado", "標準化残差", "Resíduo padronizado", "Standardisiertes Residuum", "Стандардизовани остатак", "표준화 잔차"
  ],
  [
    "这些是模型诊断值，不是自动排除规则。解释较大数值前，请核对研究设计、所选结果和来源报告。", "These are model diagnostics, not automatic exclusion rules. Confirm the study design, selected result and source report before interpreting a large value.", "Il s’agit de diagnostics du modèle, pas de règles d’exclusion automatiques. Avant d’interpréter une valeur élevée, vérifiez le plan d’étude, le résultat sélectionné et le rapport source.", "Это диагностические показатели модели, а не автоматические правила исключения. Прежде чем интерпретировать большое значение, проверьте дизайн исследования, выбранный результат и исходный отчёт.", "Son diagnósticos del modelo, no reglas automáticas de exclusión. Antes de interpretar un valor alto, confirme el diseño del estudio, el resultado seleccionado y el informe fuente.", "これはモデル診断値であり、自動除外の基準ではありません。大きな値を解釈する前に、研究デザイン、選択した結果、原資料の報告を確認してください。", "São diagnósticos do modelo, não regras automáticas de exclusão. Antes de interpretar um valor alto, confira o desenho do estudo, o resultado selecionado e o relatório de origem.", "Dies sind Modelldiagnostiken und keine automatischen Ausschlussregeln. Prüfen Sie Studiendesign, ausgewähltes Ergebnis und Quellenbericht, bevor Sie einen großen Wert interpretieren.", "Ово су дијагностички показатељи модела, а не правила за аутоматско искључивање. Пре тумачења велике вредности проверите дизајн студије, изабрани резултат и изворни извештај.", "이 값은 모형 진단값이며 자동 제외 기준이 아닙니다. 큰 값을 해석하기 전에 연구 설계, 선택한 결과 및 원자료 보고서를 확인하세요."
  ],
  [
    "正在计算研究影响诊断…已等待 {0} 秒。", "Calculating study influence diagnostics… {0} seconds elapsed.", "Calcul des diagnostics d’influence des études… {0} secondes écoulées.", "Расчёт диагностик влияния отдельных исследований… прошло {0} с.", "Calculando los diagnósticos de influencia de los estudios… han transcurrido {0} s.", "研究の影響度診断を計算中… {0} 秒経過。", "Calculando os diagnósticos de influência dos estudos… {0} s decorridos.", "Einflussdiagnostiken für Studien werden berechnet… {0} Sekunden vergangen.", "Израчунавање дијагностике утицаја студија… прошло је {0} с.", "연구 영향 진단 계산 중… {0}초 경과."
  ],
  [
    "所选结果在比较过程中发生变化，请重新运行。", "Selected results changed during comparison; run it again.", "Les résultats sélectionnés ont changé pendant la comparaison ; relancez l’analyse.", "Во время сравнения выбранные результаты изменились. Запустите сравнение ещё раз.", "Los resultados seleccionados cambiaron durante la comparación; vuelva a ejecutar el análisis.", "比較中に選択した結果が変更されました。もう一度実行してください。", "Os resultados selecionados mudaram durante a comparação; execute a análise novamente.", "Die ausgewählten Ergebnisse haben sich während des Vergleichs geändert. Führen Sie den Vergleich erneut aus.", "Изабрани резултати су се променили током поређења. Поново покрените поређење.", "비교 중 선택한 결과가 변경되었습니다. 다시 실행하세요."
  ],
  ["分析", "Analysis", "Analyse", "Анализ", "Análisis", "分析", "Análise", "Analyse", "Анализа", "분석"],
  [
    "来源", "Source", "Source", "Источник", "Fuente", "出典", "Fonte", "Quelle", "Извор", "출처"
  ],
  /* W17 批次追加：W15 GRADE + W16 撰稿/活体综述/证据地图词条（十语言；只追加） */
  [
    "GRADE 评估",
    "GRADE assessment",
    "Évaluation GRADE",
    "Оценка GRADE",
    "Evaluación GRADE",
    "GRADE 評価",
    "Avaliação GRADE",
    "GRADE-Bewertung",
    "GRADE оцена",
    "GRADE 평가"
  ],
  [
    "按 GRADE 框架评估每个结局的证据质量（高→中→低→极低）。[自动建议] 从已保存的合成/RoB/发表偏倚结果推导降级因子；间接性无法自动推导，须人工判断。修改预填值会标记「已覆盖」并记入备注。",
    "Assess the certainty of the evidence per outcome with the GRADE framework (high→moderate→low→very low). [Auto-suggest] infers downgrade factors from saved synthesis/RoB/publication-bias results; indirectness cannot be inferred automatically and needs human judgement. Editing a prefilled value marks it “overridden” and is recorded in the notes.",
    "Évaluez la certitude des preuves pour chaque critère selon GRADE (élevée → modérée → faible → très faible). [Suggestion automatique] déduit les facteurs de déclassement des résultats enregistrés (synthèse/RoB/biais de publication) ; le caractère indirect ne peut pas être déduit automatiquement et exige un jugement humain. Modifier une valeur préremplie la marque « remplacée » et l’inscrit dans les notes.",
    "Оценивайте уверенность в доказательствах по каждому исходу по системе GRADE (высокая → средняя → низкая → очень низкая). [Автоподсказка] выводит факторы снижения из сохранённых результатов синтеза/RoB/публикационного смещения; косвенность автоматически не выводится и требует экспертной оценки. Изменение предзаполненного значения помечается как «переопределено» и фиксируется в примечании.",
    "Evalúe con GRADE la certeza de la evidencia para cada desenlace (alta → moderada → baja → muy baja). [Sugerencia automática] infiere los factores de degradación a partir de los resultados guardados de síntesis/riesgo de sesgo/sesgo de publicación; el carácter indirecto de la evidencia no puede inferirse automáticamente y requiere juicio humano. Al modificar un valor prerrellenado, se marca como «Modificado manualmente» y se registra en las notas.",
    "GRADE フレームワークで各アウトカムのエビデンスの確実性を評価します（高→中→低→極低）。[自動提案] は保存済みの合成/RoB/出版バイアス結果から引き下げ因子を推定します。間接性は自動推定できず、人的判断が必要です。初期値を変更すると「上書き済み」と表示され、備考に記録されます。",
    "Avalie com o GRADE a certeza da evidência por desfecho (alta → moderada → baixa → muito baixa). [Sugestão automática] infere os fatores de rebaixamento dos resultados salvos de síntese/risco de viés/viés de publicação; a indireção não pode ser inferida automaticamente e exige julgamento humano. Alterar um valor pré-preenchido o marca como “substituído” e registra em notas.",
    "Bewerten Sie die Sicherheit der Evidenz je Endpunkt nach GRADE (hoch → moderat → niedrig → sehr niedrig). [Automatisch vorschlagen] leitet Abwertungsfaktoren aus gespeicherten Ergebnissen von Synthese/Biasrisiko/Publication-Bias ab; Indirektheit kann nicht automatisch abgeleitet werden und erfordert menschliches Urteil. Eine geänderte Voreinstellung wird als „überschrieben“ markiert und in den Notizen vermerkt.",
    "Оцените поузданост доказа за сваки исход кроз GRADE оквир (висока → умерена → ниска → врло ниска). [Аутоматски предлог] изводи факторе снижавања из сачуваних резултата синтезе/ризика пристрасности/пристрасности објављивања; посредност се не може аутоматски извести и захтева људску оцену. Измена унапред унете вредности означава се као „ручно измењена“ и бележи у напоменама.",
    "GRADE 체계로 각 결과의 근거 확실성을 평가합니다(높음→중간→낮음→매우 낮음). [자동 제안]은 저장된 합성/비뚤림 위험/출판 편향 결과에서 강등 요인을 추론합니다. 간접성은 자동 추론이 불가하여 사람의 판단이 필요합니다. 미리 채워진 값을 수정하면 “재정의됨”으로 표시되고 메모에 기록됩니다."
  ],
  [
    "导出 SoF 表",
    "Export SoF table",
    "Exporter le tableau SoF",
    "Экспортировать таблицу SoF",
    "Exportar tabla SoF",
    "SoF 表を書き出す",
    "Exportar tabela SoF",
    "SoF-Tabelle exportieren",
    "Извези SoF табелу",
    "SoF 표 내보내기"
  ],
  [
    "尚无已保存的效应量。请先在「效应量录入」中保存结果，再返回此处进行 GRADE 评估。",
    "No saved effect sizes yet — save results under “Effect entry” first, then come back for the GRADE assessment.",
    "Aucune taille d’effet enregistrée pour l’instant — enregistrez d’abord des résultats dans « Saisie des effets », puis revenez pour l’évaluation GRADE.",
    "Сохранённых величин эффекта пока нет — сначала сохраните результаты в разделе «Ввод эффектов», затем вернитесь для оценки GRADE.",
    "Aún no hay tamaños del efecto guardados: guarde primero resultados en «Entrada de efectos» y vuelva aquí para la evaluación GRADE.",
    "保存済みの効果量がありません。先に「効果量の入力」で結果を保存してから、ここで GRADE 評価を行ってください。",
    "Ainda não há tamanhos de efeito salvos — salve resultados em “Entrada de efeitos” e volte aqui para a avaliação GRADE.",
    "Noch keine gespeicherten Effektgrößen — speichern Sie zuerst Ergebnisse unter „Effekteingabe“ und kehren Sie dann für die GRADE-Bewertung zurück.",
    "Још нема сачуваних величина ефекта — прво сачувајте резултате у „Унос ефеката“, па се вратите за GRADE оцену.",
    "아직 저장된 효과 크기가 없습니다. 먼저 “효과 입력”에서 결과를 저장한 뒤 여기로 돌아와 GRADE 평가를 하세요."
  ],
  [
    "已覆盖",
    "Overridden",
    "Remplacé",
    "Переопределено",
    "Modificado manualmente",
    "上書き済み",
    "Substituído",
    "Überschrieben",
    "Ручно измењено",
    "재정의됨"
  ],
  [
    "（未命名结局）",
    "(unnamed outcome)",
    "(critère de jugement sans nom)",
    "(исход без названия)",
    "(desenlace sin nombre)",
    "（無名アウトカム）",
    "(desfecho sem nome)",
    "(unbenannter Endpunkt)",
    "(неименовани исход)",
    "(이름 없는 결과)"
  ],
  [
    "时间点：{0}",
    "Time point: {0}",
    "Moment de mesure : {0}",
    "Момент измерения: {0}",
    "Momento de medición: {0}",
    "測定時点：{0}",
    "Momento da medição: {0}",
    "Messzeitpunkt: {0}",
    "Време мерења: {0}",
    "측정 시점: {0}"
  ],
  [
    "研究设计与初始质量",
    "Study design and starting certainty",
    "Design d’étude et certitude initiale",
    "Дизайн исследования и исходная уверенность",
    "Diseño del estudio y certeza inicial",
    "研究デザインと初期の確実性",
    "Desenho do estudo e certeza inicial",
    "Studiendesign und Ausgangssicherheit",
    "Дизајн студије и почетна поузданост",
    "연구 설계와 초기 확실성"
  ],
  [
    "结局重要性",
    "Outcome importance",
    "Importance du critère de jugement",
    "Важность исхода",
    "Importancia del desenlace",
    "アウトカムの重要性",
    "Importância do desfecho",
    "Bedeutung des Endpunkts",
    "Значај исхода",
    "결과의 중요도"
  ],
  [
    "观察性升级因子",
    "Upgrade factors for observational evidence",
    "Facteurs de rehaussement (études observationnelles)",
    "Факторы повышения для наблюдательных исследований",
    "Factores de mejora (estudios observacionales)",
    "観察研究の引き上げ因子",
    "Fatores de melhoria (estudos observacionais)",
    "Aufwertungsfaktoren für Beobachtungsstudien",
    "Фактори подизања за опсервационе студије",
    "관찰 연구 상향 요인"
  ],
  [
    "最终质量",
    "Final certainty",
    "Certitude finale",
    "Итоговая уверенность",
    "Certeza final",
    "最終的な確実性",
    "Certeza final",
    "Finale Sicherheit",
    "Финална поузданост",
    "최종 확실성"
  ],
  [
    "覆盖备注",
    "Override notes",
    "Notes de remplacement",
    "Примечания о переопределении",
    "Notas de modificación manual",
    "上書き備考",
    "Notas de substituição",
    "Überschreibungsnotizen",
    "Напомене о прегажењу",
    "재정의 메모"
  ],
  ["覆盖备注（可选）", "Override notes (optional)", "Remarque sur la modification de l’évaluation (facultatif)", "Примечание к изменённой оценке (необязательно)", "Nota sobre la modificación manual (opcional)", "評価の変更に関する備考（任意）", "Nota sobre a avaliação alterada (opcional)", "Anmerkung zur geänderten Bewertung (optional)", "Напомена о измењеној процени (опционо)", "평가 변경 메모(선택 사항)"],
  [
    "自动建议",
    "Auto-suggest",
    "Suggestion automatique",
    "Автоподсказка",
    "Sugerir automáticamente",
    "自動提案",
    "Sugestão automática",
    "Automatisch vorschlagen",
    "Аутоматски предлог",
    "자동 제안"
  ],
  [
    "保存评估",
    "Save assessment",
    "Enregistrer l’évaluation",
    "Сохранить оценку",
    "Guardar evaluación",
    "評価を保存",
    "Salvar avaliação",
    "Bewertung speichern",
    "Сачувај оцену",
    "평가 저장"
  ],
  [
    "初始 {0} − 降级 {1} + 升级 {2} → 最终 {3}",
    "Start {0} − downgrade {1} + upgrade {2} → final {3}",
    "Départ {0} − déclassement {1} + rehaussement {2} → final {3}",
    "Старт {0} − снижение {1} + повышение {2} → итог {3}",
    "Inicio {0} − degradación {1} + mejora {2} → final {3}",
    "初期 {0} − 引き下げ {1} + 引き上げ {2} → 最終 {3}",
    "Início {0} − rebaixamento {1} + melhoria {2} → final {3}",
    "Start {0} − Abwertung {1} + Aufwertung {2} → Ende {3}",
    "Почетак {0} − снижавање {1} + подизање {2} → финално {3}",
    "시작 {0} − 강등 {1} + 상향 {2} → 최종 {3}"
  ],
  [
    "不一致性",
    "Inconsistency",
    "Incohérence",
    "Несогласованность",
    "Inconsistencia",
    "不整合性",
    "Inconsistência",
    "Inkonsistenz",
    "Недоследност",
    "불일치성"
  ],
  [
    "间接性",
    "Indirectness",
    "Caractère indirect",
    "Косвенность",
    "Evidencia indirecta",
    "間接性",
    "Indireção",
    "Indirektheit",
    "Индиректност",
    "간접성"
  ],
  [
    "不精确性", "Imprecision", "Imprécision", "Неточность", "Imprecisión", "不精確性", "Imprecisão", "Unpräzision", "Непрецизност", "불정확성"
  ],
  [
    "发表偏倚",
    "Publication bias",
    "Biais de publication",
    "Публикационное смещение",
    "Sesgo de publicación",
    "出版バイアス",
    "Viés de publicação",
    "Publication-Bias",
    "Пристрасност објављивања",
    "출판 편향"
  ],
  [
    "大效应",
    "Large effect",
    "Grand effet",
    "Большой эффект",
    "Gran efecto",
    "大きな効果",
    "Grande efeito",
    "Großer Effekt",
    "Велик ефекат",
    "큰 효과"
  ],
  [
    "剂量反应",
    "Dose response",
    "Relation dose-réponse",
    "Доза-эффект",
    "Relación dosis-respuesta",
    "用量反応",
    "Relação dose-resposta",
    "Dosis-Wirkungs-Beziehung",
    "Однос доза-одговор",
    "용량-반응"
  ],
  [
    "合理混杂",
    "Plausible confounding",
    "Facteurs de confusion plausibles",
    "Правдоподобное смешение",
    "Confusión plausible",
    "もっともらしい交絡",
    "Confusão plausível",
    "Plausible Störgrößen",
    "Веродостојни збуњујући фактори",
    "개연성 있는 교란"
  ],
  [
    "无降级",
    "No downgrade",
    "Aucun déclassement",
    "Без снижения",
    "Sin degradación",
    "引き下げなし",
    "Sem rebaixamento",
    "Keine Abwertung",
    "Без снижавања",
    "강등 없음"
  ],
  [
    "严重(-1)",
    "Serious (-1)",
    "Sérieux (-1)",
    "Серьёзно (-1)",
    "Serio (-1)",
    "重大（-1）",
    "Sério (-1)",
    "Ernst (-1)",
    "Озбиљно (-1)",
    "심각함(-1)"
  ],
  [
    "非常严重(-2)",
    "Very serious (-2)",
    "Très sérieux (-2)",
    "Очень серьёзно (-2)",
    "Muy serio (-2)",
    "非常に重大（-2）",
    "Muito sério (-2)",
    "Sehr ernst (-2)",
    "Врло озбиљно (-2)",
    "매우 심각함(-2)"
  ],
  [
    "极其严重(-3)",
    "Extremely serious (-3)",
    "Extrêmement sérieux (-3)",
    "Крайне серьёзно (-3)",
    "Extremadamente serio (-3)",
    "極めて重大（-3）",
    "Extremamente sério (-3)",
    "Äußerst ernst (-3)",
    "Изузетно озбиљно (-3)",
    "극도로 심각함(-3)"
  ],
  [
    "无升级",
    "No upgrade",
    "Aucun rehaussement",
    "Без повышения",
    "Sin mejora",
    "引き上げなし",
    "Sem melhoria",
    "Keine Aufwertung",
    "Без подизања",
    "상향 없음"
  ],
  [
    "升级(+1)",
    "Upgrade (+1)",
    "Rehaussement (+1)",
    "Повышение (+1)",
    "Mejora (+1)",
    "引き上げ（+1）",
    "Melhoria (+1)",
    "Aufwertung (+1)",
    "Подизање (+1)",
    "상향(+1)"
  ],
  [
    "升级(+2)",
    "Upgrade (+2)",
    "Rehaussement (+2)",
    "Повышение (+2)",
    "Mejora (+2)",
    "引き上げ（+2）",
    "Melhoria (+2)",
    "Aufwertung (+2)",
    "Подизање (+2)",
    "상향(+2)"
  ],
  [
    "RCT（初始质量：高）",
    "RCT (starting certainty: high)",
    "ECR (certitude initiale : élevée)",
    "РКИ (исходная уверенность: высокая)",
    "ECA (certeza inicial: alta)",
    "RCT（初期の確実性：高）",
    "ECR (certeza inicial: alta)",
    "RCT (Ausgangssicherheit: hoch)",
    "РЦТ (почетна поузданост: висока)",
    "RCT(초기 확실성: 높음)"
  ],
  [
    "观察性研究（初始质量：低）",
    "Observational (starting certainty: low)",
    "Observationnel (certitude initiale : faible)",
    "Наблюдательное (исходная уверенность: низкая)",
    "Observacional (certeza inicial: baja)",
    "観察研究（初期の確実性：低）",
    "Observacional (certeza inicial: baixa)",
    "Beobachtungsstudie (Ausgangssicherheit: niedrig)",
    "Опсервациона (почетна поузданост: ниска)",
    "관찰 연구(초기 확실성: 낮음)"
  ],
  [
    "诊断准确性（初始质量：高）",
    "Diagnostic accuracy (starting certainty: high)",
    "Précision diagnostique (certitude initiale : élevée)",
    "Диагностическая точность (исходная уверенность: высокая)",
    "Exactitud diagnóstica (certeza inicial: alta)",
    "診断精度（初期の確実性：高）",
    "Acurácia diagnóstica (certeza inicial: alta)",
    "Diagnostische Genauigkeit (Ausgangssicherheit: hoch)",
    "Дијагностичка тачност (почетна поузданост: висока)",
    "진단 정확도(초기 확실성: 높음)"
  ],
  [
    "中",
    "Moderate",
    "Modérée",
    "Средняя",
    "Moderada",
    "中",
    "Moderada",
    "Mittel",
    "Умерена",
    "중간"
  ],
  [
    "极低",
    "Very low",
    "Très faible",
    "Очень низкая",
    "Muy baja",
    "極めて低い",
    "Muito baixa",
    "Sehr niedrig",
    "Врло ниска",
    "매우 낮음"
  ],
  [
    "关键结局",
    "Critical outcome",
    "Critère de jugement critique",
    "Критический исход",
    "Desenlace crítico",
    "クリティカルなアウトカム",
    "Desfecho crítico",
    "Kritischer Endpunkt",
    "Критични исход",
    "핵심 결과"
  ],
  [
    "重要结局",
    "Important outcome",
    "Critère de jugement important",
    "Важный исход",
    "Desenlace importante",
    "重要なアウトカム",
    "Desfecho importante",
    "Wichtiger Endpunkt",
    "Важан исход",
    "중요 결과"
  ],
  [
    "不重要结局",
    "Outcome of limited importance",
    "Critère de jugement peu important",
    "Исход ограниченной важности",
    "Desenlace de poca importancia",
    "重要でないアウトカム",
    "Desfecho de pouca importância",
    "Endpunkt von begrenzter Bedeutung",
    "Малозначајан исход",
    "덜 중요한 결과"
  ],
  [
    "GRADE 证据概要（Summary of Findings）",
    "GRADE Summary of Findings",
    "Résumé GRADE des preuves (Summary of Findings)",
    "Краткое изложение доказательств GRADE (Summary of Findings)",
    "Resumen GRADE de la evidencia (Summary of Findings)",
    "GRADE エビデンス概要（Summary of Findings）",
    "Resumo GRADE da evidência (Summary of Findings)",
    "GRADE-Zusammenfassung der Evidenz (Summary of Findings)",
    "GRADE преглед доказа (Summary of Findings)",
    "GRADE 근거 요약(Summary of Findings)"
  ],
  [
    "下载 SoF CSV",
    "Download SoF CSV",
    "Télécharger le CSV SoF",
    "Скачать SoF CSV",
    "Descargar CSV SoF",
    "SoF CSV をダウンロード",
    "Baixar CSV SoF",
    "SoF-CSV herunterladen",
    "Преузми SoF CSV",
    "SoF CSV 내려받기"
  ],
  [
    "{0}：无信号。",
    "{0}: no signal.",
    "{0} : aucun signal.",
    "{0}: нет сигнала.",
    "{0}: sin señal.",
    "{0}：シグナルなし。",
    "{0}: sem sinal.",
    "{0}: kein Signal.",
    "{0}: нема сигнала.",
    "{0}: 신호 없음."
  ],
  [
    "无数据，需人工判断",
    "No data; needs human judgement",
    "Pas de données ; jugement humain requis",
    "Нет данных; требуется экспертная оценка",
    "Sin datos; requiere juicio humano",
    "データなし。人的判断が必要です",
    "Sem dados; exige julgamento humano",
    "Keine Daten; menschliches Urteil erforderlich",
    "Нема података; потребна људска процена",
    "데이터 없음, 사람의 판단 필요"
  ],
  [
    "规则 {0}",
    "Rule {0}",
    "Règle {0}",
    "Правило {0}",
    "Regla {0}",
    "ルール {0}",
    "Regra {0}",
    "Regel {0}",
    "Правило {0}",
    "규칙 {0}"
  ],
  [
    "{0}: {1} → {2}",
    "{0}: {1} → {2}",
    "{0} : {1} → {2}",
    "{0}: {1} → {2}",
    "{0}: {1} → {2}",
    "{0}: {1} → {2}",
    "{0}: {1} → {2}",
    "{0}: {1} → {2}",
    "{0}: {1} → {2}",
    "{0}: {1} → {2}"
  ],
  [
    "{0}: {1}→{2}",
    "{0}: {1}→{2}",
    "{0} : {1}→{2}",
    "{0}: {1}→{2}",
    "{0}: {1}→{2}",
    "{0}: {1}→{2}",
    "{0}: {1}→{2}",
    "{0}: {1}→{2}",
    "{0}: {1}→{2}",
    "{0}: {1}→{2}"
  ],
  ["该行缺少比较方向、结局或时间点，无法生成建议。", "This row is missing a comparison, outcome or time point, so a suggestion cannot be generated.", "Il manque à cette ligne une comparaison, un critère de jugement ou un moment de mesure ; aucune suggestion ne peut être générée.", "В строке не указаны сравнение, исход или момент измерения, поэтому предложение сформировать нельзя.", "Falta la comparación, el resultado o el momento de medición, por lo que no se puede generar una sugerencia.", "比較、アウトカム、測定時点のいずれかが入力されていないため、提案を作成できません。", "Falta a comparação, o desfecho ou o momento da medição; não é possível gerar uma sugestão.", "In dieser Zeile fehlen Vergleich, Endpunkt oder Messzeitpunkt; es kann kein Vorschlag erstellt werden.", "У реду недостају поређење, исход или време мерења, па предлог није могуће направити.", "이 행에 비교, 결과 또는 측정 시점이 없어 제안할 수 없습니다."],
  [
    "正在推导自动建议…",
    "Deriving auto-suggestions…",
    "Calcul des suggestions automatiques…",
    "Формирование автоподсказок…",
    "Calculando sugerencias automáticas…",
    "自動提案を生成中…",
    "Derivando sugestões automáticas…",
    "Automatische Vorschläge werden abgeleitet…",
    "Извођење аутоматских предлога…",
    "자동 제안을 도출하는 중…"
  ],
  [
    "合成口径：{0} 模型 · {1} 项研究 · 合并效应 {2}（95% CI {3} 至 {4}）· I²={5}%",
    "Synthesis basis: {0} model · {1} studies · pooled effect {2} (95% CI {3} to {4}) · I²={5}%",
    "Base de la synthèse : modèle {0} · {1} études · effet combiné {2} (IC à 95 % {3} à {4}) · I²={5} %",
    "Основа синтеза: модель {0} · исследований {1} · объединённый эффект {2} (95% ДИ {3}–{4}) · I²={5}%",
    "Base de síntesis: modelo {0} · {1} estudios · efecto combinado {2} (IC del 95 % {3} a {4}) · I²={5} %",
    "合成の前提：{0} モデル・{1} 研究・統合効果 {2}（95% CI {3}〜{4}）・I²={5}%",
    "Base da síntese: modelo {0} · {1} estudos · efeito combinado {2} (IC 95% {3} a {4}) · I²={5}%",
    "Synthesebasis: {0}-Modell · {1} Studien · Gesamteffekt {2} (95-%-KI {3} bis {4}) · I²={5} %",
    "Основа синтезе: модел {0} · {1} студија · обједињени ефекат {2} (95% ИП {3} до {4}) · I²={5}%",
    "합성 기준: {0} 모형 · 연구 {1}건 · 통합 효과 {2}(95% CI {3}~{4}) · I²={5}%"
  ],
  [
    "发表偏倚检验不可用（研究数不足或单组指标），该因子需人工评估。",
    "The publication-bias test is unavailable (too few studies or a single-arm measure); assess this factor manually.",
    "Le test de biais de publication est indisponible (études insuffisantes ou mesure à un seul groupe) ; évaluez ce facteur manuellement.",
    "Тест публикационного смещения недоступен (слишком мало исследований или одногрупповый показатель); оцените этот фактор вручную.",
    "La prueba de sesgo de publicación no está disponible (demasiados pocos estudios o una medida de un solo grupo); evalúe este factor manualmente.",
    "出版バイアス検定は利用できません（研究数不足または単群指標）。この因子は手動で評価してください。",
    "O teste de viés de publicação não está disponível (poucos estudos ou medida de grupo único); avalie este fator manualmente.",
    "Der Publication-Bias-Test ist nicht verfügbar (zu wenige Studien oder Ein-Gruppen-Maß); bewerten Sie diesen Faktor manuell.",
    "Тест пристрасности објављивања није доступан (премало студија или једногрупна мера); оцените овај фактор ручно.",
    "출판 편향 검정을 사용할 수 없습니다(연구 수 부족 또는 단일군 지표). 이 요인은 직접 평가하세요."
  ],
  [
    "以上为自动建议；间接性完全依赖人工判断。请逐项确认或覆盖。",
    "These are auto-suggestions; indirectness relies entirely on human judgement. Confirm or override each item.",
    "Ce sont des suggestions automatiques ; le caractère indirect repose entièrement sur le jugement humain. Confirmez ou remplacez chaque item.",
    "Это автоподсказки; косвенность полностью зависит от экспертной оценки. Подтвердите или переопределите каждый пункт.",
    "Estas son sugerencias automáticas; la evaluación de la evidencia indirecta depende por completo del juicio humano. Confirme o modifique cada elemento.",
    "これらは自動提案です。間接性は完全に人的判断に依存します。各項目を確認または上書きしてください。",
    "Estas são sugestões automáticas; a indireção depende inteiramente de julgamento humano. Confirme ou substitua cada item.",
    "Dies sind automatische Vorschläge; Indirektheit hängt ganz vom menschlichen Urteil ab. Bestätigen oder überschreiben Sie jeden Punkt.",
    "Ово су аутоматски предлози; посредност у потпуности зависи од људске оцене. Потврдите или ручно измените сваку ставку.",
    "자동 제안입니다. 간접성은 전적으로 사람의 판단에 의존합니다. 각 항목을 확인하거나 재정의하세요."
  ],
  [
    "已按自动建议预填（初始质量：{0}，建议最终质量：{1}）。",
    "Prefilled from auto-suggestions (starting certainty: {0}; suggested final certainty: {1}).",
    "Prérempli d’après les suggestions automatiques (certitude initiale : {0} ; certitude finale suggérée : {1}).",
    "Предзаполнено по автоподсказкам (исходная уверенность: {0}; предложенная итоговая: {1}).",
    "Prerrellenado con las sugerencias automáticas (certeza inicial: {0}; certeza final sugerida: {1}).",
    "自動提案に基づいて初期値を設定しました（初期の確実性：{0}、提案される最終確実性：{1}）。",
    "Pré-preenchido com as sugestões automáticas (certeza inicial: {0}; certeza final sugerida: {1}).",
    "Aus automatischen Vorschlägen vorbelegt (Ausgangssicherheit: {0}; vorgeschlagene finale Sicherheit: {1}).",
    "Унапред унето по аутоматским предлозима (почетна поузданост: {0}; предложена финална: {1}).",
    "자동 제안으로 미리 채웠습니다(초기 확실성: {0}, 제안된 최종 확실성: {1})."
  ],
  [
    "自动建议失败：",
    "Auto-suggest failed: ",
    "Échec de la suggestion automatique : ",
    "Ошибка автоподсказки: ",
    "Error de la sugerencia automática: ",
    "自動提案に失敗：",
    "Falha na sugestão automática: ",
    "Automatischer Vorschlag fehlgeschlagen: ",
    "Аутоматски предлог није успео: ",
    "자동 제안 실패: "
  ],
  ["该行缺少比较方向、结局或时间点，无法保存。请补全后重试。", "This row is missing a comparison, outcome or time point and cannot be saved. Complete the missing fields and try again.", "Il manque à cette ligne une comparaison, un critère de jugement ou un moment de mesure ; elle ne peut pas être enregistrée. Complétez les champs manquants et réessayez.", "В строке не указаны сравнение, исход или момент измерения, поэтому сохранить её нельзя. Заполните недостающие поля и повторите попытку.", "Falta la comparación, el resultado o el momento de medición, por lo que no se puede guardar. Complete los campos y vuelva a intentarlo.", "比較、アウトカム、測定時点のいずれかが入力されていないため保存できません。不足項目を入力して再試行してください。", "Falta a comparação, o desfecho ou o momento da medição, então não é possível salvar. Preencha os campos e tente novamente.", "In dieser Zeile fehlen Vergleich, Endpunkt oder Messzeitpunkt. Ergänzen Sie die fehlenden Angaben und versuchen Sie es erneut.", "У реду недостају поређење, исход или време мерења, па чување није могуће. Попуните поља и покушајте поново.", "이 행에 비교, 결과 또는 측정 시점이 없어 저장할 수 없습니다. 누락된 항목을 입력한 뒤 다시 시도하세요."],
  [
    "正在保存 GRADE 评估…",
    "Saving the GRADE assessment…",
    "Enregistrement de l’évaluation GRADE…",
    "Сохранение оценки GRADE…",
    "Guardando la evaluación GRADE…",
    "GRADE 評価を保存中…",
    "Salvando a avaliação GRADE…",
    "GRADE-Bewertung wird gespeichert…",
    "Чување GRADE оцене…",
    "GRADE 평가 저장 중…"
  ],
  ["✓ 已保存（最终质量已重新计算：{0}）。", "✓ Saved (final certainty recalculated: {0}).", "✓ Enregistré (certitude finale recalculée : {0}).", "✓ Сохранено (итоговая достоверность доказательств пересчитана: {0}).", "✓ Guardado (certeza final recalculada: {0}).", "✓ 保存しました（最終的なエビデンスの確実性を再計算しました：{0}）。", "✓ Salvo (certeza final recalculada: {0}).", "✓ Gespeichert (endgültige Evidenzsicherheit neu berechnet: {0}).", "✓ Сачувано (коначна поузданост доказа је поново израчуната: {0}).", "✓ 저장됨(최종 근거 확실성을 다시 계산함: {0})."],
  [
    "✓ 已保存「{0}」的 GRADE 评估",
    "✓ GRADE assessment saved for “{0}”",
    "✓ Évaluation GRADE enregistrée pour « {0} »",
    "✓ Оценка GRADE сохранена для «{0}»",
    "✓ Evaluación GRADE guardada para « {0} »",
    "✓「{0}」の GRADE 評価を保存しました",
    "✓ Avaliação GRADE salva para “{0}”",
    "✓ GRADE-Bewertung für „{0}“ gespeichert",
    "✓ GRADE оцена сачувана за „{0}“",
    "✓ “{0}”의 GRADE 평가를 저장했습니다"
  ],
  [
    "✓ 已生成 SoF 表（{0} 行）",
    "✓ SoF table generated ({0} rows)",
    "✓ Tableau SoF généré ({0} lignes)",
    "✓ Таблица SoF сформирована ({0} строк)",
    "✓ Tabla SoF generada ({0} filas)",
    "✓ SoF 表を生成しました（{0} 行）",
    "✓ Tabela SoF gerada ({0} linhas)",
    "✓ SoF-Tabelle erzeugt ({0} Zeilen)",
    "✓ SoF табела генерисана ({0} редова)",
    "✓ SoF 표를 생성했습니다({0}행)"
  ],
  [
    "SoF 表数据格式异常。",
    "The SoF table data has an unexpected format.",
    "Le format des données du tableau SoF est inattendu.",
    "Неожиданный формат данных таблицы SoF.",
    "El formato de los datos de la tabla SoF es inesperado.",
    "SoF 表のデータ形式が不正です。",
    "O formato dos dados da tabela SoF é inesperado.",
    "Das Datenformat der SoF-Tabelle ist unerwartet.",
    "Формат података SoF табеле је неочекиван.",
    "SoF 표 데이터 형식이 올바르지 않습니다."
  ],
  [
    "撰写稿件",
    "Write manuscript",
    "Rédiger le manuscrit",
    "Написать рукопись",
    "Redactar manuscrito",
    "原稿を執筆",
    "Redigir manuscrito",
    "Manuskript verfassen",
    "Пиши рукопис",
    "원고 작성"
  ],
  ["根据本任务中的方案、效应量、偏倚评估、GRADE 与筛选计数，按 PRISMA 2020 结构生成综述稿件框架（规则生成，非 AI 撰写）。讨论、局限性和结论三节需由作者撰写。", "Generate a PRISMA 2020-structured review manuscript outline from this task’s protocol, effect sizes, risk-of-bias assessments, GRADE ratings and screening counts. It is rule-generated, not AI-written. Authors must write the Discussion, Limitations and Conclusions sections.", "Générez un plan de manuscrit de revue suivant la structure PRISMA 2020 à partir du protocole de cette tâche, des tailles d’effet, des évaluations du risque de biais, des évaluations GRADE et des décomptes de sélection. Ce plan est généré par des règles et non rédigé par une IA. Les auteurs doivent rédiger les sections « Discussion », « Limites » et « Conclusions ».", "Сформируйте план рукописи обзора по структуре PRISMA 2020 на основе протокола, размеров эффекта, оценок риска систематической ошибки, оценок GRADE и подсчётов отбора из этой задачи. Текст создаётся по правилам, а не ИИ. Разделы «Обсуждение», «Ограничения» и «Выводы» должны написать авторы.", "Genere un esquema de manuscrito de revisión conforme a la estructura PRISMA 2020 a partir del protocolo de esta tarea, los tamaños del efecto, las evaluaciones del riesgo de sesgo, las valoraciones GRADE y los recuentos del cribado. Se genera mediante reglas; no está redactado por IA. Los autores deben redactar las secciones «Discusión», «Limitaciones» y «Conclusiones».", "このタスクのプロトコル、効果量、バイアスリスク評価、GRADE 評価、選別件数から、PRISMA 2020 構造のレビュー原稿案を生成します（ルール生成であり、AI による執筆ではありません）。考察・限界・結論の各節は著者が執筆してください。", "Gere um esboço de manuscrito de revisão de acordo com a estrutura PRISMA 2020, com base no protocolo desta tarefa, nos tamanhos de efeito, nas avaliações do risco de viés, nas avaliações GRADE e nas contagens da triagem. A geração segue regras, sem redação por IA. Os autores devem redigir as seções “Discussão”, “Limitações” e “Conclusões”.", "Erzeugen Sie anhand von Protokoll, Effektgrößen, Biasrisikobewertungen, GRADE-Einstufungen und Screening-Zahlen dieser Aufgabe einen nach PRISMA 2020 strukturierten Entwurf für ein Review-Manuskript. Der Text wird regelbasiert und nicht durch KI erstellt. Die Abschnitte Diskussion, Limitationen und Schlussfolgerungen müssen die Autoren selbst verfassen.", "Направите нацрт рукописа прегледа у структури PRISMA 2020 на основу протокола, величина ефекта, процена ризика пристрасности, GRADE оцена и бројања селекције у овом задатку. Текст се генерише по правилима, а не помоћу вештачке интелигенције. Одељке Дискусија, Ограничења и Закључци треба да напишу аутори.", "이 작업의 프로토콜, 효과 크기, 비뚤림 위험 평가, GRADE 평가 및 선별 건수를 바탕으로 PRISMA 2020 구조의 리뷰 원고 개요를 생성합니다. 규칙에 따라 생성되며 AI가 작성하지 않습니다. 논의, 한계 및 결론은 저자가 작성해야 합니다."],
  [
    "稿件章节",
    "Manuscript sections",
    "Sections du manuscrit",
    "Разделы рукописи",
    "Secciones del manuscrito",
    "原稿のセクション",
    "Seções do manuscrito",
    "Manuskriptabschnitte",
    "Одељци рукописа",
    "원고 섹션"
  ],
  [
    "需手动撰写",
    "Manual writing required",
    "Rédaction manuelle requise",
    "Требуется ручное написание",
    "Requiere redacción manual",
    "手動での執筆が必要",
    "Requer redação manual",
    "Manuelle Bearbeitung nötig",
    "Потребно ручно писање",
    "수동 작성 필요"
  ],
  [
    "需手动撰写：{0}",
    "Manual writing required: {0}",
    "Rédaction manuelle requise : {0}",
    "Требуется ручное написание: {0}",
    "Requiere redacción manual: {0}",
    "手動での執筆が必要：{0}",
    "Requer redação manual: {0}",
    "Manuelle Bearbeitung nötig: {0}",
    "Потребно ручно писање: {0}",
    "수동 작성 필요: {0}"
  ],
  [
    "全不选",
    "Deselect all",
    "Tout désélectionner",
    "Снять все",
    "Deseleccionar todo",
    "すべて選択解除",
    "Desmarcar tudo",
    "Alle abwählen",
    "Поништи све",
    "모두 선택 해제"
  ],
  [
    "全选",
    "Select all",
    "Tout sélectionner",
    "Выбрать все",
    "Seleccionar todo",
    "すべて選択",
    "Marcar tudo",
    "Alle auswählen",
    "Изабери све",
    "모두 선택"
  ],
  [
    "稿件格式",
    "Manuscript format",
    "Format du manuscrit",
    "Формат рукописи",
    "Formato del manuscrito",
    "原稿の形式",
    "Formato do manuscrito",
    "Manuskriptformat",
    "Формат рукописа",
    "원고 형식"
  ],
  [
    "参考文献格式",
    "Reference style",
    "Style bibliographique",
    "Стиль ссылок",
    "Estilo de referencias",
    "参考文献の形式",
    "Estilo de referências",
    "Zitierstil",
    "Стил референци",
    "참고문헌 형식"
  ],
  [
    "稿件文献范围",
    "References covered by the manuscript",
    "Périmètre des références du manuscrit",
    "Охват литературы в рукописи",
    "Alcance de las referencias del manuscrito",
    "原稿に収録する文献の範囲",
    "Âmbito das referências do manuscrito",
    "Literaturumfang des Manuskripts",
    "Обухват литературе у рукопису",
    "원고에 포함할 문헌 범위"
  ],
  [
    "仅纳入文献",
    "Included reports only",
    "Rapports inclus uniquement",
    "Только включённые публикации",
    "Solo informes incluidos",
    "採用文献のみ",
    "Apenas relatórios incluídos",
    "Nur eingeschlossene Berichte",
    "Само укључени извештаји",
    "포함된 문헌만"
  ],
  [
    "当前全库文献（含未纳入）",
    "Entire current library (including reports not included)",
    "Bibliothèque actuelle complète (y compris les rapports non inclus)",
    "Вся текущая библиотека (включая невключённые публикации)",
    "Toda la biblioteca actual (también los informes no incluidos)",
    "現在のライブラリの全件（未採用の文献を含む）",
    "Toda a biblioteca atual (incluindo relatórios não incluídos)",
    "Gesamte aktuelle Bibliothek (einschließlich nicht eingeschlossener Berichte)",
    "Цела тренутна библиотека (са неукљученим извештајима)",
    "현재 문헌함 전체 (미포함 문헌 포함)"
  ],
  [
    "流程图沿用冻结快照。研究特征和参考文献取自当前文献库。",
    "The flow diagram uses the frozen snapshot. Study characteristics and references use the current library.",
    "Le diagramme de flux utilise l’instantané figé. Les caractéristiques des études et les références proviennent de la bibliothèque actuelle.",
    "Диаграмма отбора использует зафиксированный снимок. Характеристики исследований и ссылки берутся из текущей библиотеки.",
    "El diagrama de flujo usa la instantánea congelada. Las características y referencias proceden de la biblioteca actual.",
    "フロー図には固定済みスナップショットを使用します。研究特性と参考文献は現在のライブラリに基づきます。",
    "O fluxograma usa o instantâneo congelado. As características dos estudos e as referências vêm da biblioteca atual.",
    "Das Flussdiagramm nutzt den eingefrorenen Stand. Studienmerkmale und Literaturangaben stammen aus der aktuellen Bibliothek.",
    "Дијаграм тока користи замрзнути снимак. Карактеристике студија и референце потичу из тренутне библиотеке.",
    "흐름도는 확정된 스냅샷을 사용합니다. 연구 특성과 참고문헌은 현재 문헌함을 사용합니다."
  ],
  [
    "合并模型（稿件重算合成用）",
    "Pooling model (for the manuscript re-synthesis)",
    "Modèle de synthèse (pour la resynthèse du manuscrit)",
    "Модель объединения (для пересчёта синтеза в рукописи)",
    "Modelo de combinación (para la resíntesis del manuscrito)",
    "合併モデル（原稿の再合成用）",
    "Modelo de combinação (para a ressíntese do manuscrito)",
    "Poolmodell (für die Neusynthese des Manuskripts)",
    "Модел обједињавања (за пресинтезу рукописа)",
    "통합 모형(원고 재합성용)"
  ],
  [
    "置信区间方法（稿件重算合成用）",
    "Confidence-interval method (for the manuscript re-synthesis)",
    "Méthode d’intervalle de confiance (pour la resynthèse du manuscrit)",
    "Метод доверительного интервала (для пересчёта синтеза в рукописи)",
    "Método del intervalo de confianza (para la resíntesis del manuscrito)",
    "信頼区間の方法（原稿の再合成用）",
    "Método do intervalo de confiança (para a ressíntese do manuscrito)",
    "Konfidenzintervallmethode (für die Neusynthese des Manuskripts)",
    "Метод интервала поверења (за пресинтезу рукописа)",
    "신뢰구간 방법(원고 재합성용)"
  ],
  [
    "格式", "Format", "Format", "Формат", "Formato", "形式", "Formato", "Format", "Формат", "형식"
  ],
  [
    "嵌入图表（森林图 / PRISMA 流程图）",
    "Embed figures (forest plot / PRISMA flow diagram)",
    "Intégrer les figures (forest plot / diagramme PRISMA)",
    "Встроить рисунки (лесной график / блок-схема PRISMA)",
    "Incluir figuras (diagrama de bosque / flujo PRISMA)",
    "図表を埋め込む（フォレストプロット／PRISMA フローチャート）",
    "Embutir figuras (gráfico de floresta / fluxograma PRISMA)",
    "Abbildungen einbetten (Forest-Plot / PRISMA-Flussdiagramm)",
    "Угради слике (форест дијаграм / PRISMA дијаграм тока)",
    "그림 포함(포레스트 플롯 / PRISMA 흐름도)"
  ],
  [
    "生成并下载",
    "Generate and download",
    "Générer et télécharger",
    "Сгенерировать и скачать",
    "Generar y descargar",
    "生成してダウンロード",
    "Gerar e baixar",
    "Erzeugen und herunterladen",
    "Генериши и преузми",
    "생성 후 내려받기"
  ],
  [
    "Markdown 预览",
    "Markdown preview",
    "Aperçu Markdown",
    "Предпросмотр Markdown",
    "Vista previa Markdown",
    "Markdown プレビュー",
    "Pré-visualização Markdown",
    "Markdown-Vorschau",
    "Markdown преглед",
    "Markdown 미리보기"
  ],
  [
    "请至少勾选一个章节。",
    "Select at least one section.",
    "Sélectionnez au moins une section.",
    "Выберите хотя бы один раздел.",
    "Seleccione al menos una sección.",
    "少なくとも 1 つのセクションを選択してください。",
    "Selecione ao menos uma seção.",
    "Wählen Sie mindestens einen Abschnitt.",
    "Изаберите барем један одељак.",
    "최소 한 개의 섹션을 선택하세요."
  ],
  [
    "正在生成稿件…",
    "Generating the manuscript…",
    "Génération du manuscrit…",
    "Формирование рукописи…",
    "Generando el manuscrito…",
    "原稿を生成中…",
    "Gerando o manuscrito…",
    "Manuskript wird erzeugt…",
    "Генерисање рукописа…",
    "원고 생성 중…"
  ],
  [
    "✓ 已生成并下载：",
    "✓ Generated and downloaded: ",
    "✓ Généré et téléchargé : ",
    "✓ Сгенерировано и скачано: ",
    "✓ Generado y descargado: ",
    "✓ 生成してダウンロードしました：",
    "✓ Gerado e baixado: ",
    "✓ Erzeugt und heruntergeladen: ",
    "✓ Генерисано и преузето: ",
    "✓ 생성 후 내려받음: "
  ],
  [
    "正在生成预览…",
    "Generating the preview…",
    "Génération de l’aperçu…",
    "Формирование предпросмотра…",
    "Generando la vista previa…",
    "プレビューを生成中…",
    "Gerando a pré-visualização…",
    "Vorschau wird erzeugt…",
    "Генерисање прегледа…",
    "미리보기 생성 중…"
  ],
  [
    "✓ 预览已生成（全部章节；含图内联为 SVG）。",
    "✓ Preview generated (all sections; figures inlined as SVG).",
    "✓ Aperçu généré (toutes les sections ; figures insérées en SVG).",
    "✓ Предпросмотр сформирован (все разделы; рисунки встроены как SVG).",
    "✓ Vista previa generada (todas las secciones; figuras incrustadas como SVG).",
    "✓ プレビューを生成しました（全セクション。図は SVG として埋め込み）。",
    "✓ Pré-visualização gerada (todas as seções; figuras embutidas como SVG).",
    "✓ Vorschau erzeugt (alle Abschnitte; Abbildungen als SVG eingebettet).",
    "✓ Преглед генерисан (сви одељци; слике уграђене као SVG).",
    "✓ 미리보기를 생성했습니다(전체 섹션, 그림은 SVG로 포함)."
  ],
  [
    "预览失败：",
    "Preview failed: ",
    "Échec de l’aperçu : ",
    "Ошибка предпросмотра: ",
    "Error de la vista previa: ",
    "プレビューに失敗：",
    "Falha na pré-visualização: ",
    "Vorschau fehlgeschlagen: ",
    "Преглед није успео: ",
    "미리보기 실패: "
  ],
  [
    "预览为全部章节的 Markdown；下载文件按上方勾选与格式生成。",
    "The preview shows Markdown for all sections; the downloaded file follows the selections and format above.",
    "L’aperçu montre le Markdown de toutes les sections ; le fichier téléchargé suit les sélections et le format ci-dessus.",
    "Предпросмотр показывает Markdown всех разделов; загружаемый файл формируется по отметкам и формату выше.",
    "La vista previa muestra el Markdown de todas las secciones; el archivo descargado sigue la selección y el formato de arriba.",
    "プレビューは全セクションの Markdown です。ダウンロードファイルは上の選択と形式で生成されます。",
    "A pré-visualização mostra o Markdown de todas as seções; o arquivo baixado segue as seleções e o formato acima.",
    "Die Vorschau zeigt das Markdown aller Abschnitte; die heruntergeladene Datei folgt den obigen Auswahlen und dem Format.",
    "Преглед приказује Markdown свих одељака; преузета датотека прати изборе и формат изнад.",
    "미리보기는 전체 섹션의 Markdown입니다. 내려받는 파일은 위의 선택과 형식을 따릅니다."
  ],
  [
    "生成器：{0}", "Generator: {0}", "Générateur : {0}", "Генератор: {0}", "Generador: {0}", "ジェネレーター：{0}", "Gerador: {0}", "Generator: {0}", "Генератор: {0}", "생성기: {0}"
  ],
  [
    "生成时间：{0}",
    "Generated at: {0}",
    "Généré le : {0}",
    "Время генерации: {0}",
    "Generado el: {0}",
    "生成日時：{0}",
    "Gerado em: {0}",
    "Erzeugt am: {0}",
    "Генерисано: {0}",
    "생성 시각: {0}"
  ],
  ["（未选择，将采用默认：随机效应 · DL）", "(not selected; default: random effects · DL)", "(non sélectionné ; méthode par défaut : effets aléatoires · DL)", "(не выбрано; метод по умолчанию: случайные эффекты · DL)", "(sin seleccionar; opción predeterminada: efectos aleatorios · DL)", "（未選択。既定の方法：ランダム効果・DL）", "(não selecionado; padrão: efeitos aleatórios · DL)", "(nicht gewählt; Standardeinstellung: Zufallseffekte · DL)", "(није изабрано; подразумевано: случајни ефекти · DL)", "(선택 안 함, 기본값: 무작위 효과 · DL)"],
  ["（未选择，将采用默认：正态 / Wald）", "(not selected; default: normal / Wald)", "(non sélectionné ; méthode par défaut : normale / Wald)", "(не выбрано; метод по умолчанию: нормальное распределение / Wald)", "(sin seleccionar; opción predeterminada: normal / Wald)", "（未選択。既定の方法：正規 / Wald）", "(não selecionado; padrão: normal / Wald)", "(nicht gewählt; Standardeinstellung: Normalverteilung / Wald)", "(није изабрано; подразумевано: нормална расподела / Wald)", "(선택 안 함, 기본값: 정규분포 / Wald)"],
  [
    "活体综述",
    "Living review",
    "Revue vivante",
    "Живой обзор",
    "Revisión viva",
    "リビングレビュー",
    "Revisão viva",
    "Living Review",
    "Живи преглед",
    "리빙 리뷰"
  ],
  [
    "保存检索式，导入新检索到的文献，再查看去重与结果变化。PubMed 检查需单独开启；手动导入仍可使用。",
    "Save a search strategy, import newly retrieved records, then review deduplication and result changes. PubMed checks must be enabled separately; manual import remains available.",
    "Enregistrez la stratégie de recherche, importez les nouvelles références, puis consultez le dédoublonnage et l’évolution des résultats. Le contrôle PubMed doit être activé séparément ; l’importation manuelle reste disponible.",
    "Сохраните поисковую стратегию, импортируйте найденные новые публикации, затем просмотрите дедупликацию и изменения результатов. Проверку PubMed нужно включить отдельно; ручной импорт доступен.",
    "Guarde la estrategia de búsqueda, importe los nuevos registros recuperados y revise la deduplicación y los cambios en los resultados. La comprobación de PubMed debe activarse por separado; la importación manual sigue disponible.",
    "検索式を保存し、新たに検索された文献をインポートして、重複排除と結果の変化を確認します。PubMed のチェックは別途有効化が必要ですが、手動インポートは引き続き利用できます。",
    "Salve a estratégia de busca, importe os novos registros encontrados e confira a deduplicação e as mudanças nos resultados. A verificação do PubMed precisa ser ativada separadamente; a importação manual continua disponível.",
    "Speichern Sie die Suchstrategie, importieren Sie neu gefundene Literatur und prüfen Sie anschließend Dublettenbereinigung und Ergebnisänderungen. Die PubMed-Prüfung muss separat aktiviert werden; der manuelle Import bleibt verfügbar.",
    "Сачувајте стратегију претраге, увезите новопронађене публикације, па прегледајте уклањање дупликата и промене резултата. Проверу преко PubMed-а треба посебно укључити; ручни увоз је и даље доступан.",
    "검색식을 저장하고 새로 검색된 문헌을 가져온 뒤 중복 제거와 결과 변화를 확인하세요. PubMed 검사는 별도로 켜야 하며, 수동 가져오기는 계속 사용할 수 있습니다."
  ],
  [
    "检索式管理",
    "Search strategy management",
    "Gestion des stratégies de recherche",
    "Управление поисковыми стратегиями",
    "Gestión de estrategias de búsqueda",
    "検索式の管理",
    "Gerenciamento de estratégias de busca",
    "Verwaltung der Suchstrategien",
    "Управљање стратегијама претраге",
    "검색식 관리"
  ],
  [
    "尚未保存检索式。",
    "No search strategy saved yet.",
    "Aucune stratégie de recherche enregistrée.",
    "Поисковые стратегии ещё не сохранены.",
    "Aún no hay estrategia de búsqueda guardada.",
    "検索式が保存されていません。",
    "Ainda não há estratégia de busca salva.",
    "Noch keine Suchstrategie gespeichert.",
    "Још нема сачуване стратегије претраге.",
    "아직 저장된 검색식이 없습니다."
  ],
  [
    "检索式",
    "Search strategy",
    "Stratégie de recherche",
    "Поисковая стратегия",
    "Estrategia de búsqueda",
    "検索式",
    "Estratégia de busca",
    "Suchstrategie",
    "Стратегија претраге",
    "검색식"
  ],
  [
    "粘贴数据库检索式（如 PubMed 检索框中的完整检索式）",
    "Paste the database search strategy (e.g. the full query from the PubMed search box)",
    "Collez la stratégie de recherche (p. ex. la requête complète de la boîte PubMed)",
    "Вставьте поисковую стратегию базы (напр. полный запрос из строки поиска PubMed)",
    "Pegue la estrategia de búsqueda (p. ej. la consulta completa del cuadro de PubMed)",
    "データベースの検索式を貼り付けてください（例：PubMed 検索ボックスの完全な検索式）",
    "Cole a estratégia de busca do banco (ex. a consulta completa da caixa do PubMed)",
    "Fügen Sie die Suchstrategie der Datenbank ein (z. B. die vollständige Abfrage aus dem PubMed-Suchfeld)",
    "Налепите стратегију претраге базе (нпр. комплетан упит из PubMed поља за претрагу)",
    "데이터베이스 검색식을 붙여넣으세요(예: PubMed 검색창의 전체 검색식)"
  ],
  [
    "上次检索日期（可选）",
    "Last search date (optional)",
    "Date de la dernière recherche (facultatif)",
    "Дата последнего поиска (необязательно)",
    "Fecha de la última búsqueda (opcional)",
    "前回の検索日（任意）",
    "Data da última busca (opcional)",
    "Datum der letzten Suche (optional)",
    "Датум последње претраге (опционо)",
    "마지막 검색 날짜(선택)"
  ],
  [
    "上次命中数（可选）",
    "Last hit count (optional)",
    "Résultats de la dernière recherche (facultatif)",
    "Число результатов последнего поиска (необязательно)",
    "Número de resultados de la última búsqueda (opcional)",
    "前回のヒット数（任意）",
    "Número de acertos da última busca (opcional)",
    "Trefferzahl der letzten Suche (optional)",
    "Број погодака последње претраге (опционо)",
    "마지막 검색 적중 수(선택)"
  ],
  [
    "保存检索式",
    "Save search strategy",
    "Enregistrer la stratégie",
    "Сохранить стратегию",
    "Guardar estrategia",
    "検索式を保存",
    "Salvar estratégia",
    "Suchstrategie speichern",
    "Сачувај стратегију",
    "검색식 저장"
  ],
  [
    "保存 / 更新检索式",
    "Save / update search strategy",
    "Enregistrer / mettre à jour la stratégie",
    "Сохранить / обновить стратегию",
    "Guardar / actualizar estrategia",
    "検索式の保存／更新",
    "Salvar / atualizar estratégia",
    "Suchstrategie speichern / aktualisieren",
    "Сачувај / ажурирај стратегију",
    "검색식 저장 / 갱신"
  ],
  [
    "检索式（必填）",
    "Search strategy (required)",
    "Stratégie de recherche (obligatoire)",
    "Поисковая стратегия (обязательно)",
    "Estrategia de búsqueda (obligatoria)",
    "検索式（必須）",
    "Estratégia de busca (obrigatória)",
    "Suchstrategie (erforderlich)",
    "Стратегија претраге (обавезно)",
    "검색식(필수)"
  ],
  [
    "上次检索日期",
    "Last search date",
    "Date de la dernière recherche",
    "Дата последнего поиска",
    "Fecha de la última búsqueda",
    "前回の検索日",
    "Data da última busca",
    "Datum der letzten Suche",
    "Датум последње претраге",
    "마지막 검색 날짜"
  ],
  [
    "上次命中数",
    "Last hit count",
    "Nombre de résultats de la dernière recherche",
    "Число результатов последнего поиска",
    "Número de resultados de la última búsqueda",
    "前回のヒット数",
    "Número de acertos da última busca",
    "Trefferzahl der letzten Suche",
    "Број погодака последње претраге",
    "마지막 검색 적중 수"
  ],
  [
    "手动导入更新（离线）",
    "Manual import update (offline)",
    "Mise à jour par import manuel (hors ligne)",
    "Обновление ручным импортом (офлайн)",
    "Actualización por importación manual (sin conexión)",
    "手動インポートで更新（オフライン）",
    "Atualização por importação manual (offline)",
    "Update durch manuellen Import (offline)",
    "Ажурирање ручним увозом (офлајн)",
    "수동 가져오기 갱신(오프라인)"
  ],
  [
    "增量文献文件（RIS/CSV）",
    "Incremental references file (RIS/CSV)",
    "Fichier incrémental de références (RIS/CSV)",
    "Файл с дополнительными публикациями (RIS/CSV)",
    "Archivo incremental de referencias (RIS/CSV)",
    "増分文献ファイル（RIS/CSV）",
    "Arquivo incremental de referências (RIS/CSV)",
    "Inkrementelle Referenzdatei (RIS/CSV)",
    "Датотека прираштаја референци (RIS/CSV)",
    "증분 문헌 파일(RIS/CSV)"
  ],
  [
    "导入并评估影响",
    "Import and assess impact",
    "Importer et évaluer l’impact",
    "Импортировать и оценить влияние",
    "Importar y evaluar el impacto",
    "インポートして影響を評価",
    "Importar e avaliar o impacto",
    "Importieren und Auswirkung bewerten",
    "Увези и процени утицај",
    "가져와 영향 평가"
  ],
  [
    "结局层四要素用于重跑合并分析并对比前后结论；文件先经安全校验，与库内文献自动去重。",
    "The four outcome fields re-run the pooled analysis and compare conclusions before/after; the file is safety-checked first and deduplicated against the library automatically.",
    "Les quatre champs de critère relancent l’analyse poolée et comparent les conclusions avant/après ; le fichier est d’abord vérifié puis dédoublonné automatiquement avec la bibliothèque.",
    "Четыре поля исхода перезапускают объединённый анализ и сравнивают выводы до/после; файл сначала проходит проверку безопасности и автоматически дедуплицируется с библиотекой.",
    "Los cuatro campos del resultado reejecutan el análisis combinado y comparan las conclusiones antes/después; el archivo pasa primero una comprobación de seguridad y se deduplica automáticamente con la biblioteca.",
    "結局層の 4 要素で合併分析を再実行し、結論の前後を比較します。ファイルは先に安全検証を受け、ライブラリ内の文献と自動的に重複排除されます。",
    "Os quatro campos do desfecho reexecutam a análise combinada e comparam as conclusões antes/depois; o arquivo passa primeiro por verificação de segurança e é deduplicado automaticamente com a biblioteca.",
    "Die vier Endpunktfelder führen die Poolanalyse erneut aus und vergleichen die Schlussfolgerungen vorher/nachher; die Datei wird zuerst sicherheitsgeprüft und automatisch mit der Bibliothek dedupliziert.",
    "Четири поља исхода поново покрећу обједињену анализу и пореде закључке пре/после; датотека прво пролази безбедносну проверу и аутоматски се дедуплицира са библиотеком.",
    "결과층 4개 요소로 통합 분석을 재실행하고 결론의 전후를 비교합니다. 파일은 먼저 안전 검사를 받은 뒤 라이브러리의 문헌과 자동으로 중복 제거됩니다."
  ],
  [
    "增量文献文件",
    "Incremental references file",
    "Fichier incrémental de références",
    "Файл с дополнительными публикациями",
    "Archivo incremental de referencias",
    "増分文献ファイル",
    "Arquivo incremental de referências",
    "Inkrementelle Referenzdatei",
    "Датотека прираштаја референци",
    "증분 문헌 파일"
  ],
  [
    "变更报告",
    "Change report",
    "Rapport de changements",
    "Отчёт об изменениях",
    "Informe de cambios",
    "変更レポート",
    "Relatório de mudanças",
    "Änderungsbericht",
    "Извештај о изменама",
    "변경 보고서"
  ],
  [
    "尚无更新记录——导入一次增量文献或运行一次检查后，这里展示前后对比与影响评估。",
    "No update records yet — after one incremental import or one check, the before/after comparison and impact assessment appear here.",
    "Aucun historique de mise à jour — après un import incrémental ou une vérification, la comparaison avant/après et l’évaluation d’impact s’affichent ici.",
    "Записей обновлений пока нет — после одного приращения или одной проверки здесь появятся сравнение «до/после» и оценка влияния.",
    "Aún no hay registros de actualización — tras una importación incremental o una comprobación, aquí aparecen la comparación antes/después y la evaluación del impacto.",
    "更新記録がまだありません。増分インポートまたはチェックを 1 回実行すると、ここに前後比較と影響評価が表示されます。",
    "Ainda não há registros de atualização — após uma importação incremental ou uma verificação, aparecem aqui a comparação antes/depois e a avaliação de impacto.",
    "Noch keine Update-Einträge — nach einem inkrementellen Import oder einer Prüfung erscheinen hier der Vorher-nachher-Vergleich und die Bewertung der Auswirkungen.",
    "Још нема записа ажурирања — након једног прираштајног увоза или провере, овде се приказују поређење пре/после и процена утицаја.",
    "아직 갱신 기록이 없습니다. 증분 가져오기나 검증을 한 번 실행하면 전후 비교와 영향 평가가 여기에 나타납니다."
  ],
  [
    "历次更新",
    "Update history",
    "Historique des mises à jour",
    "История обновлений",
    "Historial de actualizaciones",
    "更新履歴",
    "Histórico de atualizações",
    "Update-Verlauf",
    "Историја ажурирања",
    "갱신 기록"
  ],
  [
    "开启自动监控（PubMed 插件，显式开启）",
    "Enable auto-monitoring (PubMed plugin; explicit opt-in)",
    "Activer le suivi automatique (greffon PubMed ; activation explicite)",
    "Включить автомониторинг (плагин PubMed; явное включение)",
    "Activar seguimiento automático (complemento PubMed; activación explícita)",
    "自動監視を有効化（PubMed プラグイン、明示的なオン）",
    "Ativar monitoramento automático (plugin PubMed; ativação explícita)",
    "Automatisches Monitoring aktivieren (PubMed-Plugin; ausdrücklich eingeschaltet)",
    "Укључи аутоматско праћење (PubMed додатак; изричито укључење)",
    "자동 모니터링 켜기(PubMed 플러그인, 명시적 활성화)"
  ],
  [
    "检查间隔（天）",
    "Check interval (days)",
    "Intervalle de vérification (jours)",
    "Интервал проверки (дней)",
    "Intervalo de comprobación (días)",
    "チェック間隔（日）",
    "Intervalo de verificação (dias)",
    "Prüfintervall (Tage)",
    "Интервал провере (дана)",
    "검증 간격(일)"
  ],
  [
    "立即检查",
    "Check now",
    "Vérifier maintenant",
    "Проверить сейчас",
    "Comprobar ahora",
    "今すぐチェック",
    "Verificar agora",
    "Jetzt prüfen",
    "Провери одмах",
    "지금 검증"
  ],
  [
    "开关只写入任务设置，不启动后台线程；「立即检查」为手动触发的 PubMed 增量拉取（本应用唯一联网入口），失败时自动降级为手动导入模式。",
    "The switch only writes the task setting and starts no background thread; “Check now” is a manually triggered incremental PubMed fetch (the app’s only networked entry point) and falls back to manual-import mode on failure.",
    "L’interrupteur ne fait qu’écrire le réglage de la tâche, sans thread en arrière-plan ; « Vérifier maintenant » déclenche manuellement une récupération PubMed incrémentale (seul point d’accès réseau de l’application) et bascule en mode d’import manuel en cas d’échec.",
    "Переключатель только записывает настройку задачи и не запускает фоновый поток; «Проверить сейчас» — вручную запускаемое приращение из PubMed (единственная сетевая точка приложения); при сбое автоматически включается режим ручного импорта.",
    "El interruptor solo escribe el ajuste de la tarea y no inicia ningún hilo en segundo plano; «Comprobar ahora» dispara manualmente una recuperación incremental de PubMed (único punto de acceso a la red de la aplicación) y ante fallos cambia automáticamente al modo de importación manual.",
    "スイッチはタスク設定への書き込みのみで、バックグラウンドスレッドは起動しません。「今すぐチェック」は手動で発火する PubMed 増分取得（本アプリ唯一のネットワーク入口）で、失敗時は自動的に手動インポートモードに切り替わります。",
    "A chave apenas grava a configuração da tarefa e não inicia threads em segundo plano; “Verificar agora” dispara manualmente uma coleta incremental do PubMed (único ponto de rede do aplicativo) e, em caso de falha, muda automaticamente para o modo de importação manual.",
    "Der Schalter schreibt nur die Aufgabeneinstellung und startet keinen Hintergrund-Thread; „Jetzt prüfen“ löst manuell einen inkrementellen PubMed-Abruf aus (der einzige Netzwerkzugangspunkt der App) und fällt bei einem Fehler auf den manuellen Importmodus zurück.",
    "Прекидач само уписује подешавање задатка и не покреће позадинску нит; „Провери одмах“ је ручно покренуто PubMed добављање прираштаја (једина мрежна тачка апликације) и при неуспеху аутоматски прелази на режим ручног увоза.",
    "스위치는 작업 설정만 기록하며 백그라운드 스레드를 시작하지 않습니다. “지금 검증”은 수동으로 실행하는 PubMed 증분 수집(이 앱의 유일한 네트워크 진입점)이며 실패 시 자동으로 수동 가져오기 모드로 전환됩니다."
  ],
  [
    "自动监控（可选，默认关闭）",
    "Auto-monitoring (optional, off by default)",
    "Suivi automatique (optionnel, désactivé par défaut)",
    "Автомониторинг (необязательно, по умолчанию выключен)",
    "Seguimiento automático (opcional, desactivado por defecto)",
    "自動監視（任意、既定で無効）",
    "Monitoramento automático (opcional, desativado por padrão)",
    "Automatisches Monitoring (optional, standardmäßig aus)",
    "Аутоматско праћење (опционо, подразумевано искључено)",
    "자동 모니터링(선택, 기본 꺼짐)"
  ],
  [
    "上次检索：{0}",
    "Last search: {0}",
    "Dernière recherche : {0}",
    "Последний поиск: {0}",
    "Última búsqueda: {0}",
    "前回の検索：{0}",
    "Última busca: {0}",
    "Letzte Suche: {0}",
    "Последња претрага: {0}",
    "마지막 검색: {0}"
  ],
  [
    "命中 {0}",
    "{0} hits",
    "{0} résultats",
    "{0} результатов",
    "{0} resultados",
    "ヒット {0} 件",
    "{0} resultados",
    "{0} Treffer",
    "{0} погодака",
    "적중 {0}건"
  ],
  [
    "一键打开 PubMed ↗",
    "Open PubMed ↗",
    "Ouvrir PubMed ↗",
    "Открыть PubMed ↗",
    "Abrir PubMed ↗",
    "PubMed を開く ↗",
    "Abrir PubMed ↗",
    "PubMed öffnen ↗",
    "Отвори PubMed ↗",
    "PubMed 열기 ↗"
  ],
  [
    "请先填写检索式。",
    "Enter the search strategy first.",
    "Saisissez d’abord la stratégie de recherche.",
    "Сначала введите поисковую стратегию.",
    "Introduzca primero la estrategia de búsqueda.",
    "先に検索式を入力してください。",
    "Informe primeiro a estratégia de busca.",
    "Geben Sie zuerst die Suchstrategie ein.",
    "Прво унесите стратегију претраге.",
    "먼저 검색식을 입력하세요."
  ],
  [
    "正在保存检索式…",
    "Saving the search strategy…",
    "Enregistrement de la stratégie…",
    "Сохранение поисковой стратегии…",
    "Guardando la estrategia de búsqueda…",
    "検索式を保存中…",
    "Salvando a estratégia de busca…",
    "Suchstrategie wird gespeichert…",
    "Чување стратегије претраге…",
    "검색식 저장 중…"
  ],
  [
    "✓ 检索式已保存（PubMed 链接由本地规则生成）。",
    "✓ Search strategy saved (the PubMed link is generated by local rules).",
    "✓ Stratégie enregistrée (le lien PubMed est généré par des règles locales).",
    "✓ Стратегия сохранена (ссылка PubMed формируется локальными правилами).",
    "✓ Estrategia guardada (el enlace de PubMed se genera con reglas locales).",
    "✓ 検索式を保存しました（PubMed リンクはローカルルールで生成）。",
    "✓ Estratégia salva (o link do PubMed é gerado por regras locais).",
    "✓ Suchstrategie gespeichert (der PubMed-Link wird durch lokale Regeln erzeugt).",
    "✓ Стратегија сачувана (PubMed линк генеришу локална правила).",
    "✓ 검색식을 저장했습니다(PubMed 링크는 로컬 규칙으로 생성)."
  ],
  [
    "✓ 检索式已保存",
    "✓ Search strategy saved",
    "✓ Stratégie enregistrée",
    "✓ Стратегия сохранена",
    "✓ Estrategia guardada",
    "✓ 検索式を保存しました",
    "✓ Estratégia salva",
    "✓ Suchstrategie gespeichert",
    "✓ Стратегија сачувана",
    "✓ 검색식을 저장했습니다"
  ],
  [
    "请先选择增量文献文件（RIS/CSV）。",
    "Choose the incremental references file (RIS/CSV) first.",
    "Choisissez d’abord le fichier incrémental de références (RIS/CSV).",
    "Сначала выберите файл с дополнительными публикациями (RIS/CSV).",
    "Elija primero el archivo incremental de referencias (RIS/CSV).",
    "先に増分文献ファイル（RIS/CSV）を選択してください。",
    "Escolha primeiro o arquivo incremental de referências (RIS/CSV).",
    "Wählen Sie zuerst die inkrementelle Referenzdatei (RIS/CSV).",
    "Прво изаберите датотеку прираштаја референци (RIS/CSV).",
    "먼저 증분 문헌 파일(RIS/CSV)을 선택하세요."
  ],
  [
    "请填写结局层的「{0}」（重跑合并分析需要）。",
    "Fill in the outcome field “{0}” (needed to re-run the pooled analysis).",
    "Renseignez le champ de critère « {0} » (nécessaire pour relancer l’analyse poolée).",
    "Заполните поле исхода «{0}» (нужно для перезапуска объединённого анализа).",
    "Complete el campo del desenlace «{0}» (necesario para volver a ejecutar el metanálisis).",
    "結局層の「{0}」を入力してください（合併分析の再実行に必要）。",
    "Preencha o campo do desfecho “{0}” (necessário para reexecutar a análise combinada).",
    "Füllen Sie das Endpunktfeld „{0}“ aus (für die erneute Poolanalyse nötig).",
    "Попуните поље исхода „{0}“ (потребно за поновно покретање обједињене анализе).",
    "결과층의 “{0}”을(를) 입력하세요(통합 분석 재실행에 필요)."
  ],
  ["正在导入并重算…（去重、机器学习热启动、重跑合并分析）", "Importing and recomputing… (dedup, Machine Learning warm start, re-running the pooled analysis)", "Import et recalcul… (déduplication, démarrage à chaud de l’apprentissage automatique, nouvelle analyse poolée)", "Импорт и пересчёт… (дедупликация, тёплый старт машинного обучения, повторный объединённый анализ)", "Importando y recalculando… (deduplicación, arranque en caliente del aprendizaje automático, reejecución del análisis combinado)", "インポートして再計算中…（重複排除、機械学習 ウォームスタート、合併分析の再実行）", "Importando e recalculando… (deduplicação, warm start de aprendizado de máquina, reexecução da análise combinada)", "Import und Neuberechnung… (Deduplizierung, ML-Warmstart, erneute Poolanalyse)", "Увоз и поновни рачун… (дедупликација, топли старт машинског учења, поновна обједињена анализа)", "가져오고 재계산하는 중…(중복 제거, 머신러닝 웜스타트, 통합 분석 재실행)"],
  [
    "✓ 增量导入完成。",
    "✓ Incremental import complete.",
    "✓ Import incrémental terminé.",
    "✓ Приращение импортировано.",
    "✓ Importación incremental completada.",
    "✓ 増分インポートが完了しました。",
    "✓ Importação incremental concluída.",
    "✓ Inkrementeller Import abgeschlossen.",
    "✓ Прираштајни увоз завршен.",
    "✓ 증분 가져오기 완료."
  ],
  [
    "✓ 增量导入完成：新增 {0} 篇，去重移除 {1} 篇",
    "✓ Incremental import complete: {0} new, {1} removed as duplicates",
    "✓ Import incrémental terminé : {0} nouveautés, {1} retirées comme doublons",
    "✓ Приращение импортировано: новых {0}, удалено дубликатов {1}",
    "✓ Importación incremental completada: {0} nuevas, {1} eliminadas por duplicado",
    "✓ 増分インポート完了：新規 {0} 件、重複除去 {1} 件",
    "✓ Importação incremental concluída: {0} novas, {1} removidas como duplicadas",
    "✓ Inkrementeller Import abgeschlossen: {0} neu, {1} als Duplikate entfernt",
    "✓ Прираштајни увоз завршен: нових {0}, уклоњено дупликата {1}",
    "✓ 증분 가져오기 완료: 신규 {0}건, 중복 제거 {1}건"
  ],
  [
    "更新时间：{0}",
    "Updated: {0}",
    "Mis à jour : {0}",
    "Обновлено: {0}",
    "Actualizado: {0}",
    "更新日時：{0}",
    "Atualizado: {0}",
    "Aktualisiert: {0}",
    "Ажурирано: {0}",
    "갱신 시각: {0}"
  ],
  [
    "本次更新",
    "This update",
    "Cette mise à jour",
    "Это обновление",
    "Esta actualización",
    "今回の更新",
    "Esta atualização",
    "Dieses Update",
    "Ово ажурирање",
    "이번 갱신"
  ],
  [
    "新增 {0} 篇",
    "{0} new records",
    "{0} nouvelles références",
    "Новых записей: {0}",
    "{0} referencias nuevas",
    "新規 {0} 件",
    "{0} novas referências",
    "{0} neue Referenzen",
    "{0} нових записа",
    "신규 {0}건"
  ],
  [
    "去重移除 {0} 篇",
    "{0} removed as duplicates",
    "{0} retirées comme doublons",
    "Удалено дубликатов: {0}",
    "{0} eliminadas por duplicado",
    "重複として除外 {0} 件",
    "{0} removidas como duplicadas",
    "{0} als Duplikate entfernt",
    "{0} уклоњено као дупликати",
    "중복으로 제거 {0}건"
  ],
  ["待新筛 {0} 篇（机器学习热启动排序）", "{0} awaiting screening (Machine Learning warm-start ranking)", "{0} en attente de sélection (classement par apprentissage automatique avec initialisation à chaud)", "{0} ожидают отбора (ранжирование на основе машинного обучения с тёплым стартом)", "{0} pendientes de cribado (orden por aprendizaje automático con arranque en caliente)", "未スクリーニング {0} 件（機械学習 ウォームスタート順）", "{0} aguardando triagem (ordenação por aprendizado de máquina com warm start)", "{0} warten auf das Screening (ML-Warmstart-Rangfolge)", "{0} чека скрининг (рангирање машинским учењем са топлим стартом)", "선별 대기 {0}건(머신러닝 웜스타트 정렬)"],
  ["机器学习排序不可用", "Machine Learning ranking unavailable", "Classement par apprentissage automatique indisponible", "ранжирование на основе машинного обучения недоступно", "Orden por aprendizaje automático no disponible", "機械学習 ランキング利用不可", "Ordenação por aprendizado de máquina indisponível", "ML-Rangfolge nicht verfügbar", "Рангирање машинским учењем недоступно", "머신러닝 정렬 사용 불가"],
  ["机器学习排序不可用：", "Machine Learning ranking unavailable: ", "Classement par apprentissage automatique indisponible : ", "ранжирование на основе машинного обучения недоступно: ", "Orden por aprendizaje automático no disponible: ", "機械学習 ランキング利用不可：", "Ordenação por aprendizado de máquina indisponível: ", "ML-Rangfolge nicht verfügbar: ", "Рангирање машинским учењем недоступно: ", "머신러닝 정렬 사용 불가: "],
  [
    "结局层",
    "Outcome layer",
    "Niveau des critères de jugement",
    "Слой исхода",
    "Nivel de desenlaces",
    "結局層",
    "Camada de desfecho",
    "Endpunktebene",
    "Слој исхода",
    "결과층"
  ],
  [
    "合并结果对比",
    "Pooled results comparison",
    "Comparaison des résultats combinés",
    "Сравнение объединённых результатов",
    "Comparación de resultados combinados",
    "統合結果の比較",
    "Comparação de resultados combinados",
    "Vergleich der Poolergebnisse",
    "Поређење обједињених резултата",
    "통합 결과 비교"
  ],
  [
    "更新前",
    "Before update",
    "Avant mise à jour",
    "До обновления",
    "Antes de actualizar",
    "更新前",
    "Antes da atualização",
    "Vor dem Update",
    "Пре ажурирања",
    "갱신 전"
  ],
  [
    "更新后",
    "After update",
    "Après mise à jour",
    "После обновления",
    "Después de actualizar",
    "更新後",
    "Depois da atualização",
    "Nach dem Update",
    "Након ажурирања",
    "갱신 후"
  ],
  [
    "I²（%）",
    "I² (%)",
    "I² (%)",
    "I² (%)",
    "I² (%)",
    "I²（%）",
    "I² (%)",
    "I² (%)",
    "I² (%)",
    "I²(%)"
  ],
  [
    "本次更新未重算合并结果（未提供完整结局层或研究数不足）。",
    "The pooled result was not recomputed this update (incomplete outcome layer or too few studies).",
    "Le résultat combiné n’a pas été recalculé lors de cette mise à jour (données sur les critères de jugement incomplètes ou nombre d’études insuffisant).",
    "Объединённый результат не пересчитан в этом обновлении (неполный слой исхода или слишком мало исследований).",
    "El resultado combinado no se recalculó en esta actualización (datos de desenlaces incompletos o muy pocos estudios).",
    "今回の更新では統合結果を再計算しませんでした（結局層が不完全か研究数不足）。",
    "O resultado combinado não foi recalculado nesta atualização (camada de desfecho incompleta ou estudos insuficientes).",
    "Das Poolergebnis wurde bei diesem Update nicht neu berechnet (Endpunktebene unvollständig oder zu wenige Studien).",
    "Обједињени резултат није поново израчунат у овом ажурирању (непотпун слој исхода или премало студија).",
    "이번 갱신에서는 통합 결과를 재계산하지 않았습니다(결과층 불완전 또는 연구 수 부족)."
  ],
  [
    "⚠ 结论已翻转（CI 跨 null 状态变化）",
    "⚠ Conclusion flipped (CI-versus-null changed)",
    "⚠ Conclusion inversée (la position de l’IC par rapport à la valeur nulle a changé)",
    "⚠ Вывод изменился на противоположный (отношение ДИ к нулю изменилось)",
    "⚠ Conclusión invertida (cambió la posición del IC respecto al valor nulo)",
    "⚠ 結論が反転しました（CI の null に対する状態が変化）",
    "⚠ Conclusão invertida (mudou a posição do IC em relação ao valor nulo)",
    "⚠ Schlussfolgerung gekippt (KI-Bezug zur Null geändert)",
    "⚠ Закључак преокренут (промена односа интервала поверења према нули)",
    "⚠ 결론이 반전되었습니다(신뢰구간의 null 관계 변화)"
  ],
  [
    "结论未翻转",
    "Conclusion not flipped",
    "Conclusion non inversée",
    "Вывод не изменился",
    "Conclusión no invertida",
    "結論は反転していません",
    "Conclusão não invertida",
    "Schlussfolgerung nicht gekippt",
    "Закључак није преокренут",
    "결론 반전 없음"
  ],
  [
    "结论已翻转",
    "Conclusion flipped",
    "Conclusion inversée",
    "Вывод изменился на противоположный",
    "Conclusión invertida",
    "結論が反転しました",
    "Conclusão invertida",
    "Schlussfolgerung gekippt",
    "Закључак преокренут",
    "결론 반전됨"
  ],
  [
    "影响评估",
    "Impact assessment",
    "Évaluation d’impact",
    "Оценка влияния",
    "Evaluación del impacto",
    "影響評価",
    "Avaliação de impacto",
    "Auswirkungsbewertung",
    "Процена утицаја",
    "영향 평가"
  ],
  [
    "新增 {0}",
    "New: {0}",
    "Nouveau : {0}",
    "Новые: {0}",
    "Nuevo: {0}",
    "新規：{0}",
    "Novo: {0}",
    "Neu: {0}",
    "Новo: {0}",
    "신규: {0}"
  ],
  [
    "✓ 自动监控已开启（无后台线程，需手动「立即检查」）",
    "✓ Auto-monitoring enabled (no background thread; use “Check now” manually)",
    "✓ Suivi automatique activé (aucun thread en arrière-plan ; utilisez « Vérifier maintenant » manuellement)",
    "✓ Автомониторинг включён (без фонового потока; запускайте «Проверить сейчас» вручную)",
    "✓ Seguimiento automático activado (sin hilo en segundo plano; use «Comprobar ahora» manualmente)",
    "✓ 自動監視を有効にしました（バックグラウンドスレッドなし。「今すぐチェック」は手動実行）",
    "✓ Monitoramento automático ativado (sem thread em segundo plano; use “Verificar agora” manualmente)",
    "✓ Automatisches Monitoring aktiviert (kein Hintergrund-Thread; „Jetzt prüfen“ manuell auslösen)",
    "✓ Аутоматско праћење укључено (без позадинске нити; „Провери одмах“ покреће се ручно)",
    "✓ 자동 모니터링을 켰습니다(백그라운드 스레드 없음, “지금 검증”은 수동 실행)."
  ],
  [
    "自动监控已关闭",
    "Auto-monitoring disabled",
    "Suivi automatique désactivé",
    "Автомониторинг выключен",
    "Seguimiento automático desactivado",
    "自動監視は無効です",
    "Monitoramento automático desativado",
    "Automatisches Monitoring deaktiviert",
    "Аутоматско праћење искључено",
    "자동 모니터링 꺼짐"
  ],
  [
    "设置自动监控失败：",
    "Failed to set auto-monitoring: ",
    "Échec du réglage du suivi automatique : ",
    "Не удалось настроить автомониторинг: ",
    "Error al configurar el seguimiento automático: ",
    "自動監視の設定に失敗：",
    "Falha ao configurar o monitoramento automático: ",
    "Automatisches Monitoring konnte nicht gesetzt werden: ",
    "Подешавање аутоматског праћења није успело: ",
    "자동 모니터링 설정 실패: "
  ],
  [
    "正在通过 PubMed 插件获取新增记录…",
    "Fetching updates via the PubMed plugin…",
    "Récupération incrémentale via le greffon PubMed…",
    "Получение приращения через плагин PubMed…",
    "Obteniendo novedades mediante el complemento PubMed…",
    "PubMed プラグインで増分を取得中…",
    "Buscando atualizações via plugin PubMed…",
    "Inkremente werden über das PubMed-Plugin abgerufen…",
    "Добављање прираштаја кроз PubMed додатак…",
    "PubMed 플러그인으로 증분을 가져오는 중…"
  ],
  [
    "网络不可达，请手动导出文件后导入。",
    "Network unreachable; export the file manually and import it.",
    "Réseau injoignable ; exportez le fichier manuellement puis importez-le.",
    "Сеть недоступна; экспортируйте файл вручную и импортируйте его.",
    "Red inaccesible; exporte el archivo manualmente e impórtelo.",
    "ネットワークに到達できません。手動でファイルをエクスポートしてインポートしてください。",
    "Rede inacessível; exporte o arquivo manualmente e importe-o.",
    "Netzwerk nicht erreichbar; exportieren Sie die Datei manuell und importieren Sie sie.",
    "Мрежа недоступна; извезите датотеку ручно и увезите је.",
    "네트워크에 접근할 수 없습니다. 파일을 수동으로 내보낸 뒤 가져오세요."
  ],
  [
    "✓ 检查完成：PubMed 拉回 {0} 篇。",
    "✓ Check complete: {0} references retrieved from PubMed.",
    "✓ Vérification terminée : {0} références récupérées de PubMed.",
    "✓ Проверка завершена: из PubMed получено публикаций: {0}.",
    "✓ Comprobación completada: {0} referencias recuperadas de PubMed.",
    "✓ チェック完了：PubMed から {0} 件を取得しました。",
    "✓ Verificação concluída: {0} referências obtidas do PubMed.",
    "✓ Prüfung abgeschlossen: {0} Referenzen aus PubMed abgerufen.",
    "✓ Провера завршена: преузето {0} референци са PubMed-а.",
    "✓ 검증 완료: PubMed에서 {0}건을 가져왔습니다."
  ],
  [
    "✓ 检查完成",
    "✓ Check complete",
    "✓ Vérification terminée",
    "✓ Проверка завершена",
    "✓ Comprobación completada",
    "✓ チェック完了",
    "✓ Verificação concluída",
    "✓ Prüfung abgeschlossen",
    "✓ Провера завршена",
    "✓ 검증 완료"
  ],
  [
    "检查失败：",
    "Check failed: ",
    "Échec de la vérification : ",
    "Ошибка проверки: ",
    "Error de comprobación: ",
    "チェックに失敗：",
    "Falha na verificação: ",
    "Prüfung fehlgeschlagen: ",
    "Провера није успела: ",
    "검증 실패: "
  ],
  [
    "手动 / 其他来源",
    "Manual / other source",
    "Manuel / autre source",
    "Вручную / другой источник",
    "Manual / otra fuente",
    "手動／その他の出典",
    "Manual / outra fonte",
    "Manuell / andere Quelle",
    "Ручно / други извор",
    "수동 / 기타 출처"
  ],
  [
    "手动导入",
    "Manual import",
    "Import manuel",
    "Ручной импорт",
    "Importación manual",
    "手動インポート",
    "Importação manual",
    "Manueller Import",
    "Ручни увоз",
    "수동 가져오기"
  ],
  [
    "PubMed 插件",
    "PubMed plugin",
    "Greffon PubMed",
    "Плагин PubMed",
    "Complemento PubMed",
    "PubMed プラグイン",
    "Plugin PubMed",
    "PubMed-Plugin",
    "PubMed додатак",
    "PubMed 플러그인"
  ],
  [
    "指标代码",
    "Measure code",
    "Code de mesure",
    "Код показателя",
    "Código de medida",
    "指標コード",
    "Código de medida",
    "Kennzahlcode",
    "Код мере",
    "지표 코드"
  ],
  [
    "指标代码（如 MD、OR）",
    "Measure code (e.g. MD, OR)",
    "Code de mesure (p. ex. MD, OR)",
    "Код показателя (напр. MD, OR)",
    "Código de medida (p. ej. MD, OR)",
    "指標コード（例：MD、OR）",
    "Código de medida (ex. MD, OR)",
    "Kennzahlcode (z. B. MD, OR)",
    "Код мере (нпр. MD, OR)",
    "지표 코드(예: MD, OR)"
  ],
  [
    "证据地图",
    "Evidence map",
    "Carte des preuves",
    "Карта доказательств",
    "Mapa de evidencia",
    "エビデンスマップ",
    "Mapa de evidências",
    "Evidenzkarte",
    "Мапа доказа",
    "근거 지도"
  ],
  [
    "按已导入文献生成分布地图，点击单元格查看文献。空白格只表示当前文献库没有记录，不代表该领域没有研究。主题聚类在本地计算。",
    "Create a distribution map from imported references and click a cell to view its records. An empty cell means only that the current library has no records there; it does not mean the field has no research. Topic clustering runs locally.",
    "Créez une carte de répartition à partir des références importées et cliquez sur une cellule pour consulter les références correspondantes. Une cellule vide indique seulement qu’aucune référence n’est présente dans la bibliothèque actuelle ; cela ne signifie pas que le domaine manque de recherches. Le regroupement thématique est calculé localement.",
    "Постройте карту распределения по импортированным публикациям и нажмите на ячейку, чтобы просмотреть публикации. Пустая ячейка означает лишь, что в текущей библиотеке нет записей; это не означает отсутствия исследований в данной области. Тематическая кластеризация выполняется локально.",
    "Genere un mapa de distribución a partir de las referencias importadas y haga clic en una celda para ver sus registros. Una celda vacía solo indica que la biblioteca actual no contiene registros allí; no significa que no haya investigaciones en ese campo. La agrupación temática se calcula localmente.",
    "インポート済み文献から分布マップを作成し、セルをクリックして文献を確認します。空のセルは現在の文献ライブラリに記録がないことだけを示し、その分野に研究がないことを意味しません。トピックのクラスタリングはローカルで計算します。",
    "Gere um mapa de distribuição com as referências importadas e clique em uma célula para ver os registros. Uma célula vazia indica apenas que não há registros na biblioteca atual; não significa que não existam pesquisas na área. O agrupamento por tema é calculado localmente.",
    "Erstellen Sie aus den importierten Referenzen eine Verteilungskarte und klicken Sie auf ein Feld, um die zugehörigen Einträge anzuzeigen. Ein leeres Feld bedeutet nur, dass die aktuelle Bibliothek dort keine Einträge enthält; es bedeutet nicht, dass es in diesem Bereich keine Forschung gibt. Die Themencluster werden lokal berechnet.",
    "Направите мапу расподеле на основу увезених референци и кликните на поље да бисте видели публикације. Празно поље само значи да у тренутној библиотеци нема записа; не значи да у тој области нема истраживања. Тематско груписање се израчунава локално.",
    "가져온 문헌으로 분포 지도를 만들고 셀을 클릭해 문헌을 확인하세요. 빈 셀은 현재 문헌 라이브러리에 기록이 없다는 뜻일 뿐, 해당 분야에 연구가 없다는 뜻은 아닙니다. 주제 군집화는 로컬에서 계산됩니다."
  ],
  [
    "X 轴维度",
    "X-axis dimension",
    "Dimension de l’axe X",
    "Измерение оси X",
    "Dimensión del eje X",
    "X 軸の次元",
    "Dimensão do eixo X",
    "X-Achsen-Dimension",
    "Димензија X осе",
    "X축 차원"
  ],
  [
    "Y 轴维度",
    "Y-axis dimension",
    "Dimension de l’axe Y",
    "Измерение оси Y",
    "Dimensión del eje Y",
    "Y 軸の次元",
    "Dimensão do eixo Y",
    "Y-Achsen-Dimension",
    "Димензија Y осе",
    "Y축 차원"
  ],
  [
    "主题聚类数",
    "Number of topic clusters",
    "Nombre de groupes thématiques",
    "Число тематических кластеров",
    "Número de grupos temáticos",
    "トピッククラスター数",
    "Número de agrupamentos temáticos",
    "Anzahl der Themencluster",
    "Број тематских кластера",
    "주제 군집 수"
  ],
  [
    "生成地图",
    "Generate map",
    "Générer la carte",
    "Сформировать карту",
    "Generar mapa",
    "マップを生成",
    "Gerar mapa",
    "Karte erzeugen",
    "Генериши мапу",
    "지도 생성"
  ],
  [
    "主题簇",
    "Topic clusters",
    "Groupes thématiques",
    "Тематические кластеры",
    "Grupos temáticos",
    "トピッククラスター",
    "Agrupamentos temáticos",
    "Themencluster",
    "Тематски кластери",
    "주제 군집"
  ],
  [
    "年份",
    "Year",
    "Année",
    "Год",
    "Año",
    "年",
    "Ano",
    "Jahr",
    "Година",
    "연도"
  ],
  [
    "期刊",
    "Journal",
    "Revue",
    "Журнал",
    "Revista",
    "学術誌",
    "Periódico",
    "Zeitschrift",
    "Часопис",
    "학술지"
  ],
  [
    "人群", "Population", "Population", "Популяция", "Población", "対象集団", "População", "Population", "Популација", "대상 집단"
  ],
  [
    "Meta 分析",
    "Meta-analysis",
    "Méta-analyse",
    "Мета-анализ",
    "Metanálisis",
    "メタ分析",
    "Metanálise",
    "Metaanalyse",
    "Мета-анализа",
    "메타분석"
  ],
  [
    "系统综述",
    "Systematic review",
    "Revue systématique",
    "Систематический обзор",
    "Revisión sistemática",
    "システマティックレビュー",
    "Revisão sistemática",
    "Systematische Übersichtsarbeit",
    "Систематски преглед",
    "체계적 문헌고찰"
  ],
  [
    "随机对照试验",
    "Randomized controlled trial",
    "Essai contrôlé randomisé",
    "Рандомизированное контролируемое исследование",
    "Ensayo clínico aleatorizado",
    "無作為化比較試験",
    "Ensaio clínico randomizado",
    "Randomisierte kontrollierte Studie",
    "Рандомизирана контролисана студија",
    "무작위 대조시험"
  ],
  [
    "队列研究",
    "Cohort study",
    "Étude de cohorte",
    "Когортное исследование",
    "Estudio de cohortes",
    "コホート研究",
    "Estudo de coorte",
    "Kohortenstudie",
    "Кохортна студија",
    "코호트 연구"
  ],
  [
    "病例对照",
    "Case-control",
    "Cas-témoins",
    "Случай-контроль",
    "Casos y controles",
    "症例対照研究",
    "Caso-controle",
    "Fall-Kontroll-Studie",
    "Студија случај-контрола",
    "사례-대조 연구"
  ],
  [
    "横断面研究",
    "Cross-sectional study",
    "Étude transversale",
    "Поперечное исследование",
    "Estudio transversal",
    "横断研究",
    "Estudo transversal",
    "Querschnittsstudie",
    "Пресечна студија",
    "단면 연구"
  ],
  [
    "儿童",
    "Children",
    "Enfants",
    "Дети",
    "Niños",
    "小児",
    "Crianças",
    "Kinder",
    "Деца",
    "소아"
  ],
  [
    "老年人群",
    "Older adults",
    "Personnes âgées",
    "Пожилые",
    "Personas mayores",
    "高齢者",
    "Idosos",
    "Ältere Menschen",
    "Старије особе",
    "노인"
  ],
  [
    "动物",
    "Animals",
    "Animaux",
    "Животные",
    "Animales",
    "動物",
    "Animais",
    "Tiere",
    "Животиње",
    "동물"
  ],
  [
    "患者",
    "Patients",
    "Patients",
    "Пациенты",
    "Pacientes",
    "患者",
    "Pacientes",
    "Patienten",
    "Пацијенти",
    "환자"
  ],
  [
    "成人",
    "Adults",
    "Adultes",
    "Взрослые",
    "Adultos",
    "成人",
    "Adultos",
    "Erwachsene",
    "Одрасли",
    "성인"
  ],
  [
    "未知年份",
    "Unknown year",
    "Année inconnue",
    "Год неизвестен",
    "Año desconocido",
    "不明な年",
    "Ano desconhecido",
    "Unbekanntes Jahr",
    "Непозната година",
    "알 수 없는 연도"
  ],
  [
    "未知期刊",
    "Unknown journal",
    "Revue inconnue",
    "Журнал неизвестен",
    "Revista desconocida",
    "不明な学術誌",
    "Periódico desconhecido",
    "Unbekannte Zeitschrift",
    "Непознат часопис",
    "알 수 없는 학술지"
  ],
  [
    "其他期刊",
    "Other journals",
    "Autres revues",
    "Другие журналы",
    "Otras revistas",
    "その他の学術誌",
    "Outros periódicos",
    "Weitere Zeitschriften",
    "Остали часописи",
    "기타 학술지"
  ],
  [
    "X 轴与 Y 轴维度不能相同。",
    "The X-axis and Y-axis dimensions must differ.",
    "Les dimensions des axes X et Y doivent être différentes.",
    "Измерения осей X и Y должны различаться.",
    "Las dimensiones de los ejes X e Y deben ser distintas.",
    "X 軸と Y 軸の次元は同じにできません。",
    "As dimensões dos eixos X e Y devem ser diferentes.",
    "Die Dimensionen der X- und Y-Achse müssen unterschiedlich sein.",
    "Димензије X и Y осе морају бити различите.",
    "X축과 Y축 차원은 같을 수 없습니다."
  ],
  [
    "正在生成证据地图…（TF-IDF 聚类 + 交叉计数）",
    "Generating the evidence map… (TF-IDF clustering + cross-counting)",
    "Génération de la carte des preuves… (regroupement TF-IDF + comptage croisé)",
    "Формирование карты доказательств… (TF-IDF кластеризация + перекрёстный подсчёт)",
    "Generando el mapa de evidencia… (agrupamiento TF-IDF + conteo cruzado)",
    "エビデンスマップを生成中…（TF-IDF クラスタリング＋交差カウント）",
    "Gerando o mapa de evidências… (agrupamento TF-IDF + contagem cruzada)",
    "Evidenzkarte wird erzeugt… (TF-IDF-Clustering + Kreuzzählung)",
    "Генерисање мапе доказа… (TF-IDF кластерисање + укрштено бројање)",
    "근거 지도 생성 중…(TF-IDF 군집화 + 교차 집계)"
  ],
  [
    "✓ 已生成：{0} 篇文献 · {1} × {2}。点击单元格查看该组合下的文献。",
    "✓ Generated: {0} references · {1} × {2}. Click a cell to list the references in that combination.",
    "✓ Généré : {0} références · {1} × {2}. Cliquez sur une cellule pour lister les références de cette combinaison.",
    "✓ Сформировано: публикаций {0} · {1} × {2}. Нажмите на ячейку, чтобы увидеть публикации этого сочетания.",
    "✓ Generado: {0} referencias · {1} × {2}. Haga clic en una celda para ver las referencias de esa combinación.",
    "✓ 生成しました：{0} 件の文献・{1} × {2}。セルをクリックするとその組み合わせの文献を表示します。",
    "✓ Gerado: {0} referências · {1} × {2}. Clique numa célula para listar as referências dessa combinação.",
    "✓ Erzeugt: {0} Referenzen · {1} × {2}. Klicken Sie auf eine Zelle, um die Referenzen dieser Kombination aufzulisten.",
    "✓ Генерисано: {0} референци · {1} × {2}. Кликните на ћелију да видите референце те комбинације.",
    "✓ 생성 완료: 문헌 {0}건 · {1} × {2}. 칸을 클릭하면 해당 조합의 문헌을 봅니다."
  ],
  [
    "当前库没有可聚类的文献（或全部文本为空）。",
    "No references can be clustered in this library (or all texts are empty).",
    "Aucune référence ne peut être regroupée dans cette bibliothèque (ou tous les textes sont vides).",
    "В этой библиотеке нет публикаций для кластеризации (или все тексты пусты).",
    "No hay referencias que agrupar en esta biblioteca (o todos los textos están vacíos).",
    "このライブラリにはクラスタリングできる文献がありません（または全テキストが空）。",
    "Não há referências a agrupar nesta biblioteca (ou todos os textos estão vazios).",
    "In dieser Bibliothek lassen sich keine Referenzen clustern (oder alle Texte sind leer).",
    "У овој библиотеци нема референци за кластерисање (или су сви текстови празни).",
    "이 라이브러리에는 군집화할 문헌이 없습니다(또는 모든 텍스트가 비어 있음)."
  ],
  [
    "证据地图热力图：{0} × {1}",
    "Evidence-map heatmap: {0} × {1}",
    "Carte thermique des preuves : {0} × {1}",
    "Тепловая карта доказательств: {0} × {1}",
    "Mapa de calor de evidencia: {0} × {1}",
    "エビデンスマップ ヒートマップ：{0} × {1}",
    "Mapa de calor de evidências: {0} × {1}",
    "Evidenz-Heatmap: {0} × {1}",
    "Топлотна мапа доказа: {0} × {1}",
    "근거 지도 히트맵: {0} × {1}"
  ],
  [
    "{0} 篇文献",
    "{0} references",
    "{0} références",
    "{0} публикаций",
    "{0} referencias",
    "文献 {0} 件",
    "{0} referências",
    "{0} Referenzen",
    "{0} референци",
    "문헌 {0}건"
  ],
  [
    "研究缺口：无研究覆盖",
    "Research gap: no studies cover this",
    "Lacune de recherche : aucune étude",
    "Пробел: нет исследований",
    "Vacío de investigación: sin estudios",
    "研究ギャップ：該当研究なし",
    "Lacuna de pesquisa: sem estudos",
    "Forschungslücke: keine Studien",
    "Празнина у истраживању: нема студија",
    "연구 공백: 해당 연구 없음"
  ],
  [
    "少",
    "Fewer",
    "Moins",
    "Меньше",
    "Menos",
    "少ない",
    "Menos",
    "Weniger",
    "Мање",
    "적음"
  ],
  [
    "多",
    "More",
    "Plus",
    "Больше",
    "Más",
    "多い",
    "Mais",
    "Mehr",
    "Више",
    "많음"
  ],
  [
    "研究缺口",
    "Research gaps",
    "Lacunes de recherche",
    "Пробелы в исследованиях",
    "Brechas de investigación",
    "研究ギャップ",
    "Lacunas de pesquisa",
    "Forschungslücken",
    "Празнине у истраживању",
    "연구 공백"
  ],
  [
    "主题簇（每簇前 {0} 个代表词）",
    "Topic clusters (top {0} terms per cluster)",
    "Groupes thématiques ({0} termes représentatifs par groupe)",
    "Тематические кластеры (по {0} характерных терминов)",
    "Grupos temáticos ({0} términos representativos por grupo)",
    "トピッククラスター（各クラスターの代表語 {0} 語）",
    "Agrupamentos temáticos ({0} termos representativos por agrupamento)",
    "Themencluster ({0} Leitbegriffe je Cluster)",
    "Тематски кластери ({0} репрезентативних појмова по кластеру)",
    "주제 군집(군집별 대표어 {0}개)"
  ],
  [
    "主题簇 {0}",
    "Topic cluster {0}",
    "Groupe thématique {0}",
    "Тематический кластер {0}",
    "Grupo temático {0}",
    "トピッククラスター {0}",
    "Agrupamento temático {0}",
    "Themencluster {0}",
    "Тематски кластер {0}",
    "주제 군집 {0}"
  ],
  [
    "{0} 篇",
    "{0} records",
    "{0} entrées bibliographiques",
    "{0} записей",
    "{0} entradas bibliográficas",
    "{0} 件",
    "{0} registros",
    "{0} Einträge",
    "{0} записа",
    "{0}건"
  ],
  [
    "（文本为空，无代表词）",
    "(empty text; no representative terms)",
    "(texte vide ; aucun terme représentatif)",
    "(пустой текст; характерных терминов нет)",
    "(texto vacío; sin términos representativos)",
    "（テキストが空のため代表語なし）",
    "(texto vazio; sem termos representativos)",
    "(leerer Text; keine Leitbegriffe)",
    "(празан текст; нема репрезентативних појмова)",
    "(텍스트가 비어 대표어 없음)"
  ],
  [
    "{0} 个空白单元格（图中虚线框）",
    "{0} empty cells (dashed frames in the figure)",
    "{0} cellules vides (cadres pointillés dans la figure)",
    "{0} пустых ячеек (пунктирные рамки на рисунке)",
    "{0} celdas vacías (marcos discontinuos en la figura)",
    "空白セル {0} 個（図内の破線枠）",
    "{0} células vazias (molduras tracejadas na figura)",
    "{0} leere Zellen (gestrichelte Rahmen in der Abbildung)",
    "{0} празних ћелија (испрекидани оквири на слици)",
    "빈 칸 {0}개(그림의 점선 테두리)"
  ],
  [
    "仅列出前 12 个；完整清单见图内虚线单元格。",
    "Only the first 12 are listed; the full list is in the dashed cells of the figure.",
    "Seuls les 12 premiers sont listés ; la liste complète est dans les cellules pointillées de la figure.",
    "Показаны только первые 12; полный список — в пунктирных ячейках рисунка.",
    "Solo se listan los 12 primeros; la lista completa está en las celdas discontinuas de la figura.",
    "先頭 12 件のみ表示。完全な一覧は図内の破線セルにあります。",
    "Apenas os 12 primeiros são listados; a lista completa está nas células tracejadas da figura.",
    "Nur die ersten 12 sind aufgelistet; die vollständige Liste steht in den gestrichelten Zellen der Abbildung.",
    "Наведено је само првих 12; потпун списак је у испрекиданим ћелијама на слици.",
    "처음 12개만 표시됩니다. 전체 목록은 그림의 점선 칸에 있습니다."
  ],
  [
    "仅显示前 50 篇，共 {0} 篇。",
    "Showing the first 50 of {0} references.",
    "Affichage des 50 premières références sur {0}.",
    "Показаны первые 50 из {0} публикаций.",
    "Se muestran las primeras 50 de {0} referencias.",
    "最初の 50 件のみ表示（全 {0} 件）。",
    "Mostrando as primeiras 50 de {0} referências.",
    "Die ersten 50 von {0} Referenzen werden angezeigt.",
    "Приказује се првих 50 од {0} референци.",
    "전체 {0}건 중 처음 50건만 표시합니다."
  ],
  [
    "该组合下没有匹配的文献。",
    "No references match this combination.",
    "Aucune référence ne correspond à cette combinaison.",
    "Под это сочетание нет публикаций.",
    "Ninguna referencia coincide con esta combinación.",
    "この組み合わせに一致する文献はありません。",
    "Nenhuma referência corresponde a esta combinação.",
    "Keine Referenzen passen zu dieser Kombination.",
    "Ниједна референца не одговара овој комбинацији.",
    "이 조합에 해당하는 문헌이 없습니다."
  ],
  [
    "文献列表不可用：分析页文献尚未加载完成，请稍后重试。",
    "Reference list unavailable: the analysis-page references have not finished loading; retry shortly.",
    "Liste de références indisponible : les références de la page d’analyse ne sont pas encore chargées ; réessayez sous peu.",
    "Список публикаций недоступен: публикации страницы анализа ещё не загрузились; повторите чуть позже.",
    "Lista de referencias no disponible: las referencias de la página de análisis aún no terminan de cargar; reintente en breve.",
    "文献一覧を利用できません：分析ページの文献がまだ読み込み完了していません。しばらくしてから再試行してください。",
    "Lista de referências indisponível: as referências da página de análise ainda não terminaram de carregar; tente novamente em breve.",
    "Referenzliste nicht verfügbar: die Referenzen der Analyseseite sind noch nicht geladen; versuchen Sie es gleich erneut.",
    "Списак референци недоступан: референце стране анализе још нису учитане; покушајте ускоро поново.",
    "문헌 목록을 사용할 수 없습니다: 분석 페이지 문헌이 아직 로드되지 않았습니다. 잠시 후 다시 시도하세요."
  ],
  ["主题簇根据当前文献库使用 TF-IDF+KMeans 自动分配。此处按另一维度（{0}）筛选文献；单篇归属不单独重算。", "Topic clusters are assigned across the current reference library using TF-IDF + K-means. This list filters by the other dimension ({0}); individual assignments are not recalculated here.", "Les groupes thématiques sont attribués à l’ensemble de la bibliothèque actuelle avec TF-IDF + K-means. Cette liste filtre selon l’autre dimension ({0}) ; les attributions individuelles ne sont pas recalculées ici.", "Тематические кластеры распределяются по текущей библиотеке публикаций методом TF-IDF + K-means. В этом списке действует фильтр по другому измерению ({0}); принадлежность отдельной публикации здесь не пересчитывается.", "Los grupos temáticos se asignan en toda la biblioteca actual mediante TF-IDF + K-means. Esta lista filtra por la otra dimensión ({0}); aquí no se recalcula la asignación de cada referencia.", "現在の文献ライブラリ全体を対象に TF-IDF + K-means でトピッククラスターを割り当てます。この一覧はもう一方の次元（{0}）で絞り込み、各文献の割り当てはここでは再計算しません。", "Os grupos temáticos são atribuídos em toda a biblioteca atual usando TF-IDF + K-means. Esta lista filtra pela outra dimensão ({0}); as atribuições individuais não são recalculadas aqui.", "Themencluster werden anhand der aktuellen Referenzbibliothek mit TF-IDF + K-means zugewiesen. Diese Liste filtert nach der anderen Dimension ({0}); einzelne Zuordnungen werden hier nicht neu berechnet.", "Тематски кластери се додељују у целој тренутној библиотеци референци методом TF-IDF + K-means. Овај списак филтрира по другој димензији ({0}); појединачне доделе се овде не прерачунавају.", "현재 문헌 라이브러리 전체를 대상으로 TF-IDF + K-means를 사용해 주제 군집을 할당합니다. 이 목록은 다른 차원({0})으로 필터링하며 개별 문헌의 할당을 여기서 다시 계산하지 않습니다."],
  ["按相同规则从当前文献库筛出 {0} 篇，与地图计数 {1} 不一致（生成地图后，文献库可能已变化）。", "Applying the same rules to the current reference library gives {0} references, compared with {1} on the map. The library may have changed since the map was generated.", "L’application des mêmes règles à la bibliothèque actuelle donne {0} références, contre {1} sur la carte. La bibliothèque a peut-être changé depuis la création de la carte.", "Применение тех же правил к текущей библиотеке публикаций даёт {0} ссылок, тогда как на карте указано {1}. После построения карты библиотека могла измениться.", "Al aplicar las mismas reglas a la biblioteca actual se obtienen {0} referencias, frente a {1} en el mapa. La biblioteca pudo cambiar desde que se generó el mapa.", "現在の文献ライブラリに同じ規則を適用すると {0} 件となり、地図の件数 {1} と一致しません。地図の作成後にライブラリが変更された可能性があります。", "A aplicação das mesmas regras à biblioteca atual resulta em {0} referências, enquanto o mapa mostra {1}. A biblioteca pode ter mudado desde a geração do mapa.", "Nach denselben Regeln ergeben sich in der aktuellen Referenzbibliothek {0} Einträge, während die Karte {1} zeigt. Die Bibliothek kann sich seit der Kartenerstellung geändert haben.", "Применом истих правила на тренутну библиотеку добија се {0} референци, док мапа приказује {1}. Библиотека се можда променила од прављења мапе.", "현재 문헌 라이브러리에 같은 규칙을 적용하면 {0}건이며 지도에는 {1}건이 표시됩니다. 지도를 만든 뒤 라이브러리가 변경되었을 수 있습니다."],
  ["至少需要两项独立研究才能合并。", "at least two independent studies are required", "Au moins deux études indépendantes sont nécessaires.", "Для объединения требуются как минимум два независимых исследования.", "Se requieren al menos dos estudios independientes.", "統合には少なくとも 2 つの独立した研究が必要です。", "São necessários pelo menos dois estudos independentes.", "Es sind mindestens zwei unabhängige Studien erforderlich.", "Потребна су најмање два независна истраживања.", "병합하려면 독립적인 연구가 두 개 이상 필요합니다."],
  ["不支持的效应指标或模型。", "unsupported measure or model", "Mesure ou modèle non pris en charge.", "Неподдерживаемый показатель или модель.", "Medida o modelo no admitido.", "未対応の効果指標またはモデルです。", "Medida ou modelo não suportado.", "Nicht unterstützte Effektmaß oder Modell.", "Неподржана мера или модел.", "지원되지 않는 효과 지표 또는 모델입니다."],
  ["轮廓似然区间至少需要三项匹配的研究效应与方差。", "profile interval needs at least three matching study effects and variances", "L’intervalle de vraisemblance profilée requiert au moins trois effets et variances d’études correspondants.", "Для профиля интервала правдоподобия нужно как минимум три совпадающих эффекта и дисперсии исследований.", "El intervalo de verosimilitud perfilada necesita al menos tres efectos y varianzas de estudios coincidentes.", "プロファイル尤度区間には一致する研究の効果と分散が少なくとも 3 組必要です。", "O intervalo de verossimilhança perfilada exige pelo menos três efeitos e variâncias de estudos correspondentes.", "Das Profil-Likelihood-Intervall erfordert mindestens drei übereinstimmende Studieneffekte und Varianzen.", "Интервал профилне вероватноће захтева најмање три одговарајућа ефекта и варијансе студија.", "프로파일 우도 구간에는 일치하는 연구 효과와 분산이 최소 세 개 필요합니다."],
  ["REML 轮廓优化失败。", "REML profile optimization failed", "Échec de l’optimisation du profil REML.", "Не удалось оптимизировать профиль REML.", "Falló la optimización del perfil REML.", "REML プロファイル最適化に失敗しました。", "Falha na otimização do perfil REML.", "REML-Profiloptimierung fehlgeschlagen.", "Оптимизација REML профила није успела.", "REML 프로파일 최적화에 실패했습니다."],
  ["此比较、结局与时间点的已选效应指标、标准化方法或方向不兼容。", "incompatible selected effect measures, standardizers or directions for this comparison/outcome/timepoint", "Les mesures d’effet, standardisations ou directions sélectionnées sont incompatibles pour cette comparaison/critère/point temporel.", "Выбранные показатели эффекта, методы стандартизации или направления несовместимы для этого сравнения/исхода/момента времени.", "Las medidas del efecto, estandarizaciones o direcciones seleccionadas son incompatibles para esta comparación/desenlace/momento.", "この比較・アウトカム・時点に対して、選択された効果指標・標準化方法・方向のいずれかが互換性がありません。", "As medidas de efeito, padronizações ou direções selecionadas são incompatíveis para esta comparação/desfecho/momento.", "Die ausgewählten Effektmaße, Standardisierungen oder Richtungen sind für diese Vergleich/Endpunkt/Zeitpunkt-Kombination unverträglich.", "Изабране мере ефекта, стандардизације или смерови нису међусобно сагласни за ово поређење/исход/временску тачку.", "이 비교/결과/시점에 대해 선택된 효과 지표, 표준화 방법 또는 방향이 호환되지 않습니다."],
  ["运行前请先选择合并模型。", "Choose a synthesis model before running this analysis.", "Choisissez d’abord un modèle de synthèse avant de lancer cette analyse.", "Сначала выберите модель объединения, затем запускайте анализ.", "Elija primero un modelo de síntesis antes de ejecutar este análisis.", "この分析を実行する前に統合モデルを選択してください。", "Escolha o modelo de síntese antes de executar esta análise.", "Wählen Sie vor dem Ausführen dieser Analyse ein Synthesemodell.", "Пре покретања ове анализе изаберите модел синтезе.", "이 분석을 실행하기 전에 통합 모델을 먼저 선택하세요."],
  ["运行前请先选择置信区间方法。", "Choose a confidence interval method before running this analysis.", "Choisissez d’abord une méthode d’intervalle de confiance avant de lancer cette analyse.", "Сначала выберите метод доверительного интервала, затем запускайте анализ.", "Elija primero un método de intervalo de confianza antes de ejecutar este análisis.", "この分析を実行する前に信頼区間の方法を選択してください。", "Escolha o método de intervalo de confiança antes de executar esta análise.", "Wählen Sie vor dem Ausführen dieser Analyse eine Konfidenzintervallmethode.", "Пре покретања ове анализе изаберите метод интервала поузданости.", "이 분석을 실행하기 전에 신뢰구간 방법을 먼저 선택하세요."],
  ["运行前请先选择效应指标。", "Choose an effect measure before running this analysis.", "Choisissez d’abord une mesure d’effet avant de lancer cette analyse.", "Сначала выберите показатель эффекта, затем запускайте анализ.", "Elija primero una medida del efecto antes de ejecutar este análisis.", "この分析を実行する前に効果指標を選択してください。", "Escolha a medida de efeito antes de executar esta análise.", "Wählen Sie vor dem Ausführen dieser Analyse ein Effektmaß.", "Пре покретања ове анализе изаберите меру ефекта.", "이 분석을 실행하기 전에 효과 지표를 먼저 선택하세요."],
  ["运行合并分析前，请先选择：{0}。", "Before running the synthesis, choose: {0}.", "Avant de lancer la synthèse, choisissez : {0}.", "Перед запуском объединения выберите: {0}.", "Antes de ejecutar la síntesis, elija: {0}.", "統合解析の実行前に選択してください：{0}。", "Antes de executar a síntese, escolha: {0}.", "Wählen Sie vor dem Ausführen der Synthese: {0}.", "Пре покретања синтезе изаберите: {0}.", "통합 분석을 실행하기 전에 선택하세요: {0}."],
  ["修正 HKSJ 区间需要随机效应模型。", "Modified HKSJ intervals require a random-effects model.", "Les intervalles HKSJ modifiés exigent un modèle à effets aléatoires.", "Модифицированные интервалы HKSJ требуют модель со случайными эффектами.", "Los intervalos HKSJ modificados requieren un modelo de efectos aleatorios.", "修正 HKSJ 区間にはランダム効果モデルが必要です。", "Intervalos HKSJ modificados exigem um modelo de efeitos aleatórios.", "Modifizierte HKSJ-Intervalle erfordern ein Modell mit zufälligen Effekten.", "Модификовани HKSJ интервали захтевају модел са случајним ефектима.", "수정 HKSJ 구간에는 무작위 효과 모델이 필요합니다."],
  ["、", ", ", ", ", ", ", ", ", "、", ", ", ", ", ", ", "、"],
  /* r8 FL4（MM10-07 含 MM11-12 增量 / MM9-06）：此前未登记的分析面板字面量，
     以及合成页 effect_scale 长串的 term 反查对（en 必须与后端
     review_analysis._synthesis_effect_scale_label 的字面逐字一致）。 */
  ["SE（分析尺度）", "SE (analysis scale)", "Erreur type (échelle d'analyse)", "SE (шкала анализа)", "EE (escala de análisis)", "SE（分析尺度）", "EP (escala de análise)", "SE (Analyseskala)", "SE (скала анализе)", "SE(분석 척도)"],
  ["边际 Q（抽样方差）", "Marginal Q (sampling variance)", "Q marginal (variance d'échantillonnage)", "Маргинальный Q (выборочная дисперсия)", "Q marginal (varianza de muestreo)", "周辺 Q（サンプリング分散）", "Q marginal (variância de amostragem)", "Marginales Q (Stichprobenvarianz)", "Маргинални Q (варијанса узорковања)", "주변 Q(표본 분산)"],
  ["协方差来源或假设（必填）", "Covariance source or assumption (required)", "Source ou hypothèse de covariance (obligatoire)", "Источник или предположение ковариации (обязательно)", "Fuente o supuesto de covarianza (obligatorio)", "共分散の出典または仮定（必須）", "Fonte ou pressuposição de covariância (obrigatório)", "Kovarianzquelle oder -annahme (erforderlich)", "Извор или претпоставка коваријансе (обавезно)", "공분산 출처 또는 가정(필수)"],
  ["例如：原文表 3 的相关系数，或预设假设及理由", "e.g. the correlation in Table 3 of the paper, or a preset assumption and rationale", "p. ex. la corrélation du tableau 3 de l'article, ou une hypothèse prédéfinie et sa justification", "напр., коэффициент корреляции из табл. 3 статьи или заранее заданное допущение с обоснованием", "p. ej. la correlación de la tabla 3 del artículo, o un supuesto predefinido y su justificación", "例：原文表 3 の相関係数、または所定の仮定とその根拠", "p. ex. a correlação da tabela 3 do artigo, ou um pressuposto predefinido e a justificativa", "z. B. die Korrelation aus Tabelle 3 der Originalarbeit oder eine gesetzte Annahme mit Begründung", "нпр. корелација из табеле 3 оригиналног рада, или унапред задата претпоставка и образложење", "예: 원문 표 3의 상관계수, 또는 미리 정한 가정과 그 근거"],
  ["比较、时间点或效应指标已变化，请重新载入结果", "The comparison, time point or effect measure has changed; reload the results", "La comparaison, le point temporel ou la mesure d'effet a changé ; rechargez les résultats", "Сравнение, момент времени или показатель эффекта изменились; загрузите результаты заново", "La comparación, el momento o la medida de efecto han cambiado; vuelva a cargar los resultados", "比較・時点・効果指標が変更されました。結果を再読み込みしてください", "A comparação, o momento ou a medida de efeito mudou; recarregue os resultados", "Vergleich, Zeitpunkt oder Effektmaß hat sich geändert; laden Sie die Ergebnisse neu", "Поређење, временска тачка или мера ефекта се променила; поново учитајте резултате", "비교, 시점 또는 효과 지표가 변경되었습니다. 결과를 다시 불러오세요"],
  ["查看协方差与输入快照", "View covariance and input snapshot", "Voir la covariance et l'instantané des entrées", "Просмотреть ковариацию и снимок входных данных", "Ver la covarianza y la captura de entradas", "共分散と入力スナップショットを表示", "Ver covariância e captura das entradas", "Kovarianz und Eingabe-Snapshot anzeigen", "Прикажи коваријансу и снимак уноса", "공분산과 입력 스냅샷 보기"],
  ["请先填写比较和时间点", "Enter the comparison and time point first", "Saisissez d'abord la comparaison et le point temporel", "Сначала укажите сравнение и момент времени", "Indique primero la comparación y el momento", "先に比較と時点を入力してください", "Informe primeiro a comparação e o momento", "Geben Sie zuerst Vergleich und Zeitpunkt an", "Прво унесите поређење и временску тачку", "먼저 비교와 시점을 입력하세요"],
  ["此层至少需要两个已选用的结局", "This layer needs at least two selected outcomes", "Cette couche requiert au moins deux critères sélectionnés", "Для этого слоя нужно не менее двух выбранных исходов", "Esta capa necesita al menos dos desenlaces seleccionados", "この層には選択したアウトカムが 2 つ以上必要です", "Esta camada precisa de pelo menos dois desfechos selecionados", "Diese Ebene benötigt mindestens zwei ausgewählte Endpunkte", "Овај слој захтева бар два изабрана исхода", "이 층에는 선택한 결과가 두 개 이상 필요합니다"],
  ["请先载入当前层的结果", "Load the results for the current layer first", "Chargez d'abord les résultats de la couche actuelle", "Сначала загрузите результаты текущего слоя", "Cargue primero los resultados de la capa actual", "先に現在の層の結果を読み込んでください", "Carregue primeiro os resultados da camada atual", "Laden Sie zuerst die Ergebnisse der aktuellen Ebene", "Прво учитајте резултате текућег слоја", "먼저 현재 층의 결과를 불러오세요"],
  ["协方差必须是有限数值", "Covariance values must be finite", "Les valeurs de covariance doivent être finies", "Значения ковариации должны быть конечными", "Los valores de covarianza deben ser finitos", "共分散は有限の数値でなければなりません", "Os valores de covariância devem ser finitos", "Kovarianzwerte müssen endlich sein", "Вредности коваријансе морају бити коначне", "공분산 값은 유한수여야 합니다"],
  ["至少需要两项独立研究", "At least two independent studies are required", "Au moins deux études indépendantes sont requises", "Требуются как минимум два независимых исследования", "Se requieren al menos dos estudios independientes", "独立した研究が 2 つ以上必要です", "São necessários pelo menos dois estudos independentes", "Mindestens zwei unabhängige Studien sind erforderlich", "Потребна су најмање две независне студије", "독립 연구가 두 개 이상 필요합니다"],
  ["每个结局至少需要两项独立研究", "Each outcome needs at least two independent studies", "Chaque critère requiert au moins deux études indépendantes", "Для каждого исхода нужно не менее двух независимых исследований", "Cada desenlace necesita al menos dos estudios independientes", "各アウトカムには独立した研究が 2 つ以上必要です", "Cada desfecho precisa de pelo menos dois estudos independentes", "Jeder Endpunkt benötigt mindestens zwei unabhängige Studien", "Сваки исход захтева најмање две независне студије", "각 결과마다 독립 연구가 두 개 이상 필요합니다"],
  ["请选择相关结局联合合并模型", "Choose a joint synthesis model for correlated outcomes", "Choisissez un modèle de synthèse joint pour les critères corrélés", "Выберите модель совместного объединения для коррелированных исходов", "Elija un modelo de síntesis conjunta para desenlaces correlacionados", "相関するアウトカムの同時統合モデルを選択してください", "Escolha um modelo de síntese conjunta para desfechos correlacionados", "Wählen Sie ein gemeinsames Synthesemodell für korrelierte Endpunkte", "Изаберите заједнички модел синтезе за корелисане исходе", "상관된 결과를 위한 결합 통합 모형을 선택하세요"],
  /* r8.1 FL4：dependent-synthesis 的 REML 结局数下限校验此前是裸英文字面
     （非中文界面直出英文、且非中文界面也无从翻译），改为 T() 模板并补十语词条。 */
  ["随机效应 REML 模型要求 2 至 8 个结局", "Random-effects REML requires two to eight outcomes", "Le modèle REML à effets aléatoires exige de deux à huit critères", "Модель REML со случайными эффектами требует от двух до восьми исходов", "El modelo REML de efectos aleatorios requiere de dos a ocho desenlaces", "ランダム効果 REML モデルは 2～8 個のアウトカムを必要とします", "O modelo REML de efeitos aleatórios exige de dois a oito desfechos", "Das Random-Effects-REML-Modell erfordert zwei bis acht Endpunkte", "Модел REML са случајним ефектима захтева од два до осам исхода", "무작위 효과 REML 모형에는 결과가 2개에서 8개 필요합니다"],
  ["拟合方法：{0}；结点：{1}；参照剂量：{2}", "Fit method: {0}; knots: {1}; reference dose: {2}", "Méthode d'ajustement : {0} ; nœuds : {1} ; dose de référence : {2}", "Метод подгонки: {0}; узлы: {1}; референтная доза: {2}", "Método de ajuste: {0}; nodos: {1}; dosis de referencia: {2}", "当てはめ方法：{0}；ノット：{1}；参照用量：{2}", "Método de ajuste: {0}; nós: {1}; dose de referência: {2}", "Anpassungsmethode: {0}; Knoten: {1}; Referenzdosis: {2}", "Метода уклапања: {0}; чворови: {1}; референтна доза: {2}", "적합 방법: {0}; 매듭점: {1}; 참조 용량: {2}"],
  ["方法来源：", "Method sources:", "Sources des méthodes : ", "Источники методов: ", "Fuentes del método: ", "方法の出典：", "Fontes do método: ", "Methodenquellen: ", "Извори метода: ", "방법 출처: "],
  ["比值尺度", "Ratio scale", "Échelle des rapports", "Шкала отношений", "Escala de razones", "比率尺度", "Escala de razões", "Verhältnisskala", "Скала односа", "비율 척도"],
  ["森林图数据不含有限的效应值或区间端点，无法建立坐标系；请检查效应值与 SE。", "Forest data lack finite effect values or interval endpoints; a coordinate system cannot be built. Check the effect values and SEs.", "Les données du forest plot ne contiennent ni effets finis ni bornes d'intervalle ; aucun système de coordonnées ne peut être construit. Vérifiez les effets et les ET.", "Данные лесовицы не содержат конечных значений эффекта или границ интервала; построить систему координат невозможно. Проверьте значения эффекта и SE.", "Los datos del diagrama de bosque carecen de efectos finitos o extremos de intervalo; no se puede construir un sistema de coordenadas. Compruebe los efectos y los EE.", "フォレストプロットデータに有限の効果量または区間端点がなく、座標系を構築できません。効果量と SE を確認してください。", "Os dados da floresta não contêm efeitos finitos nem extremos de intervalo; não é possível construir um sistema de coordenadas. Verifique os efeitos e os EP.", "Die Forest-Plot-Daten enthalten keine endlichen Effekte oder Intervallgrenzen; ein Koordinatensystem kann nicht erstellt werden. Prüfen Sie Effektwerte und SE.", "Подаци шумског дијаграма немају коначне ефекте или границе интервала; координатни систем не може да се изгради. Проверите вредности ефеката и SE.", "숲 그림 데이터에 유한한 효과값이나 구간 끝점이 없어 좌표계를 만들 수 없습니다. 효과값과 SE를 확인하세요."],
  ["τ² 非中心卡方近似区间", "τ² non-central chi-square approximate interval", "Intervalle approximatif du χ² non central pour τ²", "Приближённый интервал τ² на основе нецентрального χ²", "Intervalo aproximado de χ² no central para τ²", "τ² 非心カイ二乗近似区間", "Intervalo aproximado de χ² não central para τ²", "Approximatives τ²-Intervall per nichtzentralem χ²", "Апроксимативни интервал τ² помоћу нецентралног χ²", "τ² 비중심 카이제곱 근사 구간"],
  ["τ² Q-profile 区间", "τ² Q-profile interval", "Intervalle de profil Q pour τ²", "Интервал профиля Q для τ²", "Intervalo de perfil Q para τ²", "τ² Q プロファイル区間", "Intervalo de perfil Q para τ²", "τ²-Q-Profil-Intervall", "Интервал Q-профиля за τ²", "τ² Q-프로파일 구간"],
  ["Higgins–Thompson H 转换区间", "Higgins–Thompson H transform interval", "Intervalle transformé H de Higgins–Thompson", "Интервал преобразования H Хиггинса–Томпсона", "Intervalo de transformación H de Higgins–Thompson", "Higgins–Thompson H 変換区間", "Intervalo de transformação H de Higgins–Thompson", "Higgins–Thompson-H-Transformationsintervall", "Интервал трансформације H Хигинса–Томпсона", "Higgins–Thompson H 변환 구간"],
  ["导出 {0} 审计", "Export {0} audit", "Exporter l'audit {0}", "Экспорт аудита {0}", "Exportar auditoría {0}", "{0} 監査をエクスポート", "Exportar auditoria {0}", "{0}-Audit exportieren", "Извези аудит {0}", "{0} 감사 내보내기"],
  ["I² = max(0, (Q − df) / Q) × 100%，来自固定逆方差 Q；Q = 0 时记为 0。", "I² = max(0, (Q − df) / Q) × 100% from fixed inverse-variance Q; I² = 0 when Q = 0.", "I² = max(0, (Q − dl) / Q) × 100 % à partir du Q fixe pondéré par l'inverse de la variance ; I² = 0 lorsque Q = 0.", "I² = max(0, (Q − df) / Q) × 100 % по фиксированному Q с обратно-дисперсионными весами; I² = 0 при Q = 0.", "I² = max(0, (Q − gl) / Q) × 100 % a partir de la Q fija de varianza inversa; I² = 0 cuando Q = 0.", "I² = max(0, (Q − df) / Q) × 100%（固定逆分散 Q に基づく）。Q = 0 のとき I² = 0。", "I² = max(0, (Q − gl) / Q) × 100% a partir da Q fixa de variância inversa; I² = 0 quando Q = 0.", "I² = max(0, (Q − df) / Q) × 100 % aus dem fixen invers-varianz-gewichteten Q; I² = 0, wenn Q = 0.", "I² = max(0, (Q − df) / Q) × 100 % из фиксног Q са тежинама обрнуте варијансе; I² = 0 када је Q = 0.", "I² = max(0, (Q − df) / Q) × 100%(고정 역분산 Q 기준). Q = 0이면 I² = 0."],
  ["HSROC 参数", "HSROC parameter", "Paramètre HSROC", "Параметр HSROC", "Parámetro HSROC", "HSROC パラメータ", "Parâmetro HSROC", "HSROC-Parameter", "Параметар HSROC", "HSROC 매개변수"],
  ["准确度与阈值方差位于其潜在 HSROC 参数尺度上。仅描述性 HSROC 曲线与参数：不提供 HSROC 参数置信区间或形状显著性检验。另有双变量预测区域时会在图中单独显示。", "Accuracy and threshold variances are on their latent HSROC parameter scales. Descriptive HSROC curve and parameters only: no HSROC parameter CI or shape significance test. The separate bivariate prediction region is shown on the plot when available.", "Les variances d'exactitude et de seuil sont sur leurs échelles latentes de paramètres HSROC. Courbe et paramètres HSROC descriptifs uniquement : pas d'IC de paramètre HSROC ni de test de significativité de la forme. La région de prédiction bivariée séparée est montrée sur le graphique si disponible.", "Дисперсии точности и порога находятся на своих латентных шкалах параметров HSROC. Приводятся только описательные кривая и параметры HSROC: доверительных интервалов параметров HSROC и теста значимости формы нет. Отдельная область двумерного прогноза показывается на графике при наличии.", "Las varianzas de exactitud y de umbral están en sus escalas latentes de parámetros HSROC. Solo curva y parámetros HSROC descriptivos: sin IC de parámetros HSROC ni prueba de significación de la forma. La región de predicción bivariada separada se muestra en el gráfico cuando está disponible.", "精度と閾値の分散は、潜在 HSROC パラメータの尺度上にあります。記述的な HSROC 曲線とパラメータのみであり、HSROC パラメータの信頼区間や形状の有意性検定は行いません。独立した二変量予測領域は、利用可能な場合に図に表示されます。", "As variâncias de acurácia e de limiar estão em suas escalas latentes de parâmetros HSROC. Apenas curva e parâmetros HSROC descritivos: sem IC de parâmetro HSROC ou teste de significância da forma. A região de predição bivariada separada é mostrada no gráfico quando disponível.", "Genauigkeits- und Schwellenvarianzen liegen auf ihren latenten HSROC-Paramterskalen. Nur beschreibende HSROC-Kurve und -Parameter: kein Konfidenzintervall für HSROC-Parameter und kein Signifikanztest der Form. Der separate bivariate Vorhersagebereich wird im Plot angezeigt, wenn verfügbar.", "Варијансе тачности и прага налазе се на својим латентним скалама HSROC параметара. Само дескриптивна HSROC крива и параметри: без ЦИ параметара HSROC или теста значајности облика. Одвојена биваријатна област предвиђања приказује се на графикону када је доступна.", "정확도와 임계값 분산은 잠재 HSROC 매개변수 척도에 있습니다. 기술적 HSROC 곡선과 매개변수만 제공되며 HSROC 매개변수 신뢰구간이나 형태 유의성 검정은 없습니다. 별도의 이변량 예측 영역은 가능한 경우 그림에 표시됩니다."],
  /* MM9-06：合成路径 effect_scale 长串（en 列 = 后端 _synthesis_effect_scale_label 字面） */
  ["Fisher z；结果显示为 r", "Fisher z; results shown as r", "z de Fisher ; résultats affichés en r", "z Фишера; результаты показаны как r", "z de Fisher; resultados mostrados como r", "Fisher z；結果は r として表示", "z de Fisher; resultados exibidos como r", "Fisher z; Ergebnisse als r dargestellt", "Фишеров z; резултати приказани као r", "Fisher z; 결과는 r로 표시"],
  ["logit；结果显示为比例", "logit; results shown as proportion", "logit ; résultats affichés en proportion", "logit; результаты показаны как доли", "logit; resultados mostrados como proporción", "logit；結果は割合として表示", "logit; resultados exibidos como proporção", "logit; Ergebnisse als Anteil dargestellt", "logit; резултати приказани као пропорција", "logit; 결과는 비율로 표시"],
  ["对数尺度；结果显示为发生率", "log; results shown as rate", "échelle logarithmique ; résultats affichés en taux", "логарифмическая шкала; результаты показаны как частоты", "escala logarítmica; resultados mostrados como tasas", "対数尺度；結果は発生率として表示", "escala logarítmica; resultados exibidos como taxas", "Log-Skala; Ergebnisse als Rate dargestellt", "логаритамска скала; резултати приказани као стопа", "로그 척도; 결과는 발생률로 표시"],
  ["对数尺度；结果显示为均数比", "log; results shown as ratio of means", "échelle logarithmique ; résultats affichés en rapport de moyennes", "логарифмическая шкала; результаты показаны как отношение средних", "escala logarítmica; resultados mostrados como razón de medias", "対数尺度；結果は平均値比として表示", "escala logarítmica; resultados exibidos como razão de médias", "Log-Skala; Ergebnisse als Verhältnis der Mittelwerte dargestellt", "логаритамска скала; резултати приказани као однос средњих вредности", "로그 척도; 결과는 평균 비율로 표시"],
  ["对数尺度；结果显示为配对比值比", "log; results shown as matched-pair odds ratio", "échelle logarithmique ; résultats affichés en rapport de cotes apparié", "логарифмическая шкала; результаты показаны как отношение шансов парных наблюдений", "escala logarítmica; resultados mostrados como odds ratio de pares apareados", "対数尺度；結果は対応ペアのオッズ比として表示", "escala logarítmica; resultados exibidos como razão de chances de pares pareados", "Log-Skala; Ergebnisse als Odds Ratio gepaarter Beobachtungen dargestellt", "логаритамска скала; резултати приказани као однос шанса упарених посматрања", "로그 척도; 결과는 대응쌍 오즈비로 표시"]
];
  RFLang.register(pairs);
  const bySource = new Map(pairs.flatMap(([zh,en]) => [[zh,zh],[en,zh]]));
  // Localize known messages for display. Preserve numeric strings and the source/audit response.
  const zhDisplay = new Map([
    ["Random-effects uncertainty may be understated with few studies; check a Hartung-Knapp sensitivity analysis.","研究较少时，随机效应模型可能低估不确定性。请用 Hartung–Knapp 法进行敏感性分析。"],
    ["Exploratory study-level comparison; prespecify groups and avoid causal interpretation.","此处为研究层面的探索性比较。请预先指定分组，避免作因果解释。"],
    ["Asymmetry is a small-study effect, not proof of publication bias; effect-SE correlation may distort binary-effect tests.","漏斗图不对称提示小样本研究效应，单凭不对称无法确认发表偏倚。效应量与标准误的相关性可能影响二分类结局的检验。"],
    ["Check threshold units and clinical comparability before interpreting the summary.","解释合并结果前，请核对阈值单位和临床可比性。"],
    ["Between-study covariance is near a boundary; correlation and uncertainty may be unstable.","研究间协方差接近参数边界，相关性和不确定性估计可能不稳定。"],
    ["Pooled confidence intervals are unavailable for a boundary fit.","拟合结果位于参数边界，无法提供合并估计的置信区间。"],
    ["Prediction region unavailable for a boundary fit.","拟合结果位于参数边界，无法提供预测区域。"],
    ["HSROC presentation unavailable: HSROC transformation unavailable for a near-boundary correlation","相关系数接近边界，无法进行 HSROC 变换或绘制相应曲线。"],
    ["Results are conditional on the supplied fitted parameters; the transformation neither refits the model nor propagates estimation uncertainty.","结果以给定的拟合参数为条件。此变换不重新拟合模型，也不传播参数估计的不确定性。"],
    ["The returned parameters are a reparameterization of the same fit, not a confidence or prediction region; no confidence interval is produced for them.","这些参数来自同一拟合结果的重新参数化，不表示置信区域或预测区域。此处未计算其置信区间。"],
    ["Assumes a linear response and correctly specified within-study covariance; inspect dose shape before interpretation.","该方法假定剂量与反应呈线性关系，且研究内协方差设定正确。解释结果前请检查剂量反应曲线的形态。"],
    ["two-stage linear dose-response GLS with supplied within-study covariance","两阶段线性剂量反应分析（GLS，采用提供的研究内协方差）"],
    ["difference per dose unit","每单位剂量的差值"],
    ["Blue region shows conditional between-study variation in latent sensitivity and specificity under the fitted bivariate model. It excludes sampling and fitted-parameter uncertainty; it is not a confidence region for the pooled mean. Verify Cochrane DTA Handbook ch. 10 and Reitsma et al. (2005), then cite the original methods.","蓝色区域表示在拟合的双变量模型下，潜在敏感度和特异度在研究间的条件变异。它不包括抽样和参数估计的不确定性，不能用作合并均值的置信区域。请核对 Cochrane DTA Handbook 第 10 章和 Reitsma 等（2005），并引用原始方法文献。"],
    ["Prediction region unavailable for this fit.","此拟合结果无法提供预测区域。"],
    ["HSROC presentation unavailable for this response.","此结果不支持 HSROC 展示。"],
    ["Diagnostic accuracy: sensitivity against false-positive rate","诊断准确性 · 敏感度与假阳性率"],
    ["Study points, pooled point, optional descriptive SROC, and conditional between-study prediction region. The region is not a confidence region for the pooled mean. Full parameters, study tables and method sources are in SVG metadata.","研究点、合并估计点，以及可用时显示的描述性 SROC 曲线和研究间条件预测区域。预测区域不代表合并均值的置信区域。完整参数、研究数据表及方法来源见 SVG 元数据。"],
    ["False-positive rate (1 − specificity)","假阳性率（1 − 特异度）"],
    ["Sensitivity","敏感度"],
    ["Grey: studies · Green: pooled · Brown: SROC (no CI band)","灰色为研究，绿色为合并估计，棕色为 SROC（无置信带）"],
    ["Grey: studies · Green: pooled","灰色为研究，绿色为合并估计"],
    ["Blue: conditional 95% between-study prediction region, not pooled-mean CI.","蓝色为研究间 95% 条件预测区域，不代表合并均值的置信区间。"],
    ["Prediction region unavailable; see model result for reason.","预测区域不可用，原因见模型结果。"],
    ["Method sources:","方法来源"],
    ["Check and cite the original methods. Inputs and reports are saved in this SVG.","请核对并引用原始方法文献。输入数据和报告已保存在此 SVG 中。"],
    ["Estimate","估计值"],
    ["Λ · accuracy","Λ · 准确性"],
    ["Θ · threshold","Θ · 阈值"],
    ["β · shape","β · 形状"],
    ["σα² · accuracy variance","σα² · 准确性方差"],
    ["σθ² · threshold variance","σθ² · 阈值方差"],
    ["Verify the original text and cite these methods when publishing.","发表前请核对原文并引用相关方法文献。"]
  ]);
  const term = value => {
    const raw = value == null ? '—' : String(value);
    if (raw === 'natural') return RFLang.t('自然尺度');
    if (/^zh/i.test(RFLang.get())) {
      if (zhDisplay.has(raw)) return zhDisplay.get(raw);
      const shape = raw.match(/^HSROC shape parameter beta is ([-+0-9.eE]+), not 0: accuracy varies with threshold, so the SROC curve is asymmetric [(]beta = 0, equivalently scale factor exp[(]beta[)] = 1, gives the symmetric curve[)][.] No significance test on beta is performed[.]$/);
      if (shape) return 'HSROC 形状参数 β 为 '+shape[1]+'。β 非零时，准确性随阈值变化，SROC 曲线不对称。β = 0（即 exp(β) = 1）对应对称曲线。未对 β 进行显著性检验。';
      const direction = raw.match(/^Effect direction is unconfirmed for: (.+)[.] Check each source against the stated reference dose before interpreting this pool[.]$/);
      if (direction) return '下列研究尚未确认效应方向。解释合并结果前，请按指定的参照剂量逐一核对原始来源。'+direction[1];
    }
    return RFLang.t(bySource.get(raw) || raw);
  };
  function message(value, options) {
    const raw = String(value ?? '');
    const host = document.createElement('span');
    /* 高2（F02）：options.localized 标记“调用方已用 T() 本地化的界面文案”
       （如合并分析前的校验汇总）。这类文案按当前语言直读，不再落入下方
       “疑似英文技术串”的启发式分支——否则法语等界面会把自己语言的校验
       提示误包进“暂无译文”外壳里。 */
    if (options && options.localized) {
      host.textContent = raw;
      return host;
    }
    const translated = term(raw);
    if (RFLang.get() === 'en' || translated !== raw || /[\u3400-\u9fff]/.test(raw) || !/[A-Za-z]{3}.*\s+[A-Za-z]{3}/.test(raw)) {
      host.textContent = translated; return host;
    }
    if (/^[^\n]{1,90}\((?:19|20)\d{2}[a-z]?\)[,.]/.test(raw)) {
      host.textContent = raw;
      host.lang = 'en';
      host.setAttribute('translate','no');
      host.className = 'an-citation';
      return host;
    }
    host.className = 'an-technical-message';
    const summary = document.createElement('span');
    const prefix = raw.split(';', 1)[0].trim();
    const hint = term(prefix);
    summary.textContent = hint !== prefix ? hint : RFLang.t('此信息暂未提供当前语言译文；展开可查看原文。');
    const details = document.createElement('details');
    const label = document.createElement('summary'); label.textContent = RFLang.t('查看原始信息');
    const content = document.createElement('div'); content.textContent = raw; content.lang = 'en'; content.setAttribute('translate','no');
    /* 高2（F02 “查看原始信息”点不开的兜底）：原生 details/summary 的开合
       依赖浏览器激活行为，易被样式或容器状态干扰。这里显式接管点击切换：
       preventDefault 阻止原生默认切换后自行 open 取反，双击路径唯一，
       展开不再依赖任何外部条件。 */
    label.addEventListener('click', event => {
      event.preventDefault();
      details.open = !details.open;
    });
    label.addEventListener('keydown', event => {
      if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); details.open = !details.open; }
    });
    details.append(label,content); host.append(summary,details); return host;
  }
  window.RFAnalysisLocale = Object.freeze({term,message});
})();

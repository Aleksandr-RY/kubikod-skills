# Навыки ИИ-агента для разработки игр

Каталог из 25 навыков, по которым мы на канале «Куб и Код» делаем игры с ИИ-агентами: от рисунка героя до проверенной сборки. Навык - это папка с файлом `SKILL.md`: инструкция, справки и скрипты, которые агент читает и выполняет сам. Подходит для Claude Code и других агентов, которые понимают формат SKILL.md.

Для кого: для тех, кто делает игру на **Unity** (URP) и **Blender** вместе с ИИ-агентом и хочет, чтобы агент работал по проверенному порядку, а не «на глаз». Навыки заточены под тёмную изометрическую ARPG, но большая часть (герой, анимации, интерфейс, звук, сборка) годится для любой 3D-игры.

Витрина с кнопками скачивания: https://ramadan95.github.io/kubikod-skills/

## Каталог по этапам

### С чего начать

Карта всех этапов: какие навыки читать, в каком порядке и как принимать работу.

| Навык | Что умеет |
|---|---|
| [game-dev-map](skills/game-dev-map/README.md) | Карта 6 этапов разработки игры на Unity: какие навыки читать на каждом этапе, что сдать и как принимать. |

### Этап 1. Герой

От рисунка героя до 3D-модели со своим скелетом: чистый референс, детали, тело, сборка, кости.

| Навык | Что умеет |
|---|---|
| [character-reference](skills/character-reference/README.md) | Из рисунка героя делает чистый лист для 3D: разбор брака, главный вид в A-позе, виды сзади, сбоку и без плаща. |
| [game-character-parts](skills/game-character-parts/README.md) | Режет референс героя на детали: одежда, тело, волосы, броня - каждая вещь в видах спереди, сбоку и сзади, с описью слотов. |
| [character-body](skills/character-body/README.md) | Собирает базовое тело героя по видам фигуры и портретам в фоновом Blender с MPFB: узнаваемое лицо, открытые кисти, готово к скелету. |
| [parts-by-hand](skills/parts-by-hand/README.md) | Строит тело и сменные детали (броню, наручи, ткань, волосы, оружие) кодом в Blender по картинкам и размерам, без генератора. |
| [existing-character-parts](skills/existing-character-parts/README.md) | Принимает чужую модель или комплект GLB/FBX, делает опись и разбирает на отдельные именованные детали. |
| [generated-character-parts](skills/generated-character-parts/README.md) | Принимает детали героя из 3D-генераторов (Hunyuan 3D, Tripo и подобных), чистит меш и облегчает с сохранением текстур. |
| [character-assembly](skills/character-assembly/README.md) | Собирает героя из тела и деталей до проверенной модели перед скелетом: посадка брони по меткам тела, слои, ткань, подмышка, LOD. |
| [character-rig](skills/character-rig/README.md) | Ставит свой скелет и веса героя в Blender без Mixamo и авторигов и выводит в Unity как Humanoid или Generic. |
| [character-motion](skills/character-motion/README.md) | Как строить персонажа так, чтобы он двигался: деление брони у суставов, точки вращения, нахлёсты, зазоры, бюджет треугольников. |
| [character-look](skills/character-look/README.md) | Свет, цвет и материалы 3D-персонажа: текстура без нарисованного света, кожа, глаза, ткань и металл, сверка цвета с рисунком числами. |

### Этап 2. Враги

Состав врагов и боссов, читаемость с игровой камеры; люди идут путём героя, звери и монстры - своим.

| Навык | Что умеет |
|---|---|
| [enemies-and-bosses](skills/enemies-and-bosses/README.md) | Враги и боссы изометрической ARPG: роли, элита, боссы с фазами, читаемость с игровой камеры, дешёвая толпа и приёмка листом «ряд». |
| [creature-body](skills/creature-body/README.md) | Тело существа с нечеловеческой анатомией - зверь на 4 лапах, паук, крылатые, змей - в Blender и свой скелет Generic для Unity. |

### Этап 3. Локация

План уровня, модульный набор, сборка в Unity, свет и вид сцены.

| Навык | Что умеет |
|---|---|
| [game-level-design](skills/game-level-design/README.md) | Превращает задачу уровня в проверяемый план: маршруты, бои, проходимость, - и применяет одобренный план в сцене (навык на английском). |
| [location-kit](skills/location-kit/README.md) | Модульный набор локации тёмной изометрической ARPG: модули на сетке 4 м, постройка кодом в Blender, сборка в Unity с NavMesh, свет и туман. |
| [unity-scene-composition](skills/unity-scene-composition/README.md) | Доводит вид собранной сцены Unity: кадр игровой камеры, иерархия форм, плотность, цвет, свет и «посадка» предметов (навык на английском). |

### Этап 4. Анимации и бой

Свои клипы в Blender, подключение в Unity и бой с весом удара.

| Навык | Что умеет |
|---|---|
| [blender-game-animation](skills/blender-game-animation/README.md) | Свои игровые клипы героя и врагов в Blender кодом, без Mixamo: стойка, ходьба, бег, рывок, комбо, умения, удар, смерть, с самопроверкой числами. |
| [game-animation-integration](skills/game-animation-integration/README.md) | Подключает клипы к движению и бою в Unity: импорт по clips.json, Animator для ARPG, root motion, события удара и шагов, проверка в batchmode. |
| [game-combat](skills/game-combat/README.md) | Бой изометрической ARPG на Unity: управление, удар по кадрам, отклик попадания, умения, ИИ врагов, урон и лут, босс по фазам, приёмка ботом. |

### Этап 5. Интерфейс, эффекты, звук

HUD и меню, визуальные эффекты, звук и микс - с самопроверкой без окна.

| Навык | Что умеет |
|---|---|
| [game-ui-workflow](skills/game-ui-workflow/README.md) | HUD и меню тёмной ARPG на Unity: здоровье и ярость, панель умений, полоса босса, меню, шрифт с кириллицей, проверка снимками без окна. |
| [game-vfx](skills/game-vfx/README.md) | Эффекты изометрической ARPG на Unity URP: строение по времени и слоям, свои шейдеры и текстуры, след оружия, бюджет и съёмка «без / с». |
| [game-audio-workflow](skills/game-audio-workflow/README.md) | Звук тёмной ARPG на Unity: карта звуков, тяжёлый удар слоями, микшер, звуки CC0 с описью лицензий и самопроверка файлом. |
| [elevenlabs-agent-bridge](skills/elevenlabs-agent-bridge/README.md) | Агент сам озвучивает реплики и заказывает звуковые эффекты в ElevenLabs, но не видит ключ: у каждого агента свой предел кредитов, журнал вызовов и папки для файлов. |

### Этап 6. Босс и игра целиком

Сборка, боты, запись и проверка всей игры. Босс - в навыках врагов и боя.

| Навык | Что умеет |
|---|---|
| [game-build-check](skills/game-build-check/README.md) | Сборка Windows из командной строки, единые ключи запуска, боты, запись 2560×1440 без окна и автопроверки всей игры с отчётом этапа. |
| [gameplay-visual-review](skills/gameplay-visual-review/README.md) | Проверяет визуальную правку в самой игре: честное сравнение кадров, целевые проверки поведения и запись доказательств (навык на английском). |


## Как поставить

### а) Claude Code - плагином, одной командой

В терминале:

```
claude plugin marketplace add Ramadan95/kubikod-skills && claude plugin install kubikod-game-skills@kubikod-skills
```

Или внутри Claude Code: `/plugin marketplace add Ramadan95/kubikod-skills`, затем `/plugin install kubikod-game-skills@kubikod-skills`. Ставятся все навыки сразу, обновление - `claude plugin marketplace update kubikod-skills`.

### б) Скачать zip и распаковать в папку навыков

Один навык - кнопка «Скачать .zip» на его странице или на витрине, все сразу - [kubikod-skills-all.zip](https://github.com/Ramadan95/kubikod-skills/raw/main/dist/kubikod-skills-all.zip). Распакуй так, чтобы получилось `<папка навыков>/<имя навыка>/SKILL.md`:

| Система | Для всех проектов | Только для одного проекта |
|---|---|---|
| Windows | `%USERPROFILE%\.claude\skills\` | `<папка проекта>\.claude\skills\` |
| macOS | `~/.claude/skills/` | `<папка проекта>/.claude/skills/` |
| Linux | `~/.claude/skills/` | `<папка проекта>/.claude/skills/` |

Навыки ссылаются друг на друга (например, `../character-rig/SKILL.md`), поэтому для полного пути героя ставь все навыки этапа или сразу весь архив.

### в) Другие агенты

Формат SKILL.md - открытый: папку навыка можно положить туда, откуда твой агент читает навыки (у Codex - `~/.codex/skills/`, у других - по их документации). Если агент навыков не поддерживает, дай ему в задании путь к нужному `SKILL.md` и попроси прочитать его и справки, на которые он ссылается.

## Что важно знать

- Слово «автор» в навыках - это ты, владелец игры: решения о деньгах, публикации и приёмке вида остаются за тобой.
- Навыки не тратят деньги сами: платные сервисы - только с твоего «да».
- Картинки (концепты, виды героя, иконки) - любым генератором, которым ты пользуешься; навыки описывают, что просить и как проверять результат.
- Некоторые навыки упоминают официальные навыки Unity (`unity-cli`, `project-auditor-fixes`, `urp-postprocessing` и другие). Их здесь нет: они распространяются Unity по своей лицензии и ставятся отдельно.
- Проверялось на Windows, Unity 6000.3 (URP 17), Blender 5.2. На других версиях числа и имена настроек могут отличаться.

## Лицензия

Наши навыки - MIT ([LICENSE](LICENSE)). Часть навыков основана на чужих открытых наработках под MIT и доработана нами; у каждого такого навыка рядом лежит лицензия оригинала (`LICENSE-upstream.txt` или `LICENSE.upstream`):

- [Mr. Mak Workspace](https://github.com/witnesstodark/mr-mak-workspace) (MIT): game-character-parts, character-assembly, game-level-design, blender-game-animation, game-animation-integration, game-ui-workflow, game-vfx, game-audio-workflow, gameplay-visual-review
- [tea-x-random/unity-game-skills](https://github.com/tea-x-random/unity-game-skills) (MIT): unity-scene-composition

## Канал

- YouTube: [@kubikod_studio](https://www.youtube.com/@kubikod_studio)
- Telegram: [@kubikod_studio](https://t.me/+InXj6N08jgBjZTAy)

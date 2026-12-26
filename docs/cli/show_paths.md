# Просмотр путей поиска (`chutils show-paths`)

Команда `chutils show-paths` выводит детальную информацию о том, в каких директориях и в каком приоритете `chutils` ищет
конфигурационные файлы (`config.yml`, `config.yaml`, `config.ini`, `config.json` и локальные переопределения).

Это крайне полезно при отладке в сложных окружениях (Docker, монорепозитории, виртуальные среды), чтобы понять, почему
настройки не загружаются или берутся из другой директории.

---

## Синтаксис

```bash
chutils show-paths [-h] [--json]
```

### Параметры и флаги:

| Флаг         | Описание                                                                                                                                | Обязательный |
|:-------------|:----------------------------------------------------------------------------------------------------------------------------------------|:-------------|
| **`--json`** | Вывести информацию в структурированном формате JSON. Полезно для автоматического парсинга сторонними скриптами или CI/CD инструментами. | Нет          |

---

## Примеры использования

### 1. Стандартный вывод (человекочитаемый)

```bash
chutils show-paths
```

*Вывод в консоли (в виде таблицы `rich`, если библиотека `rich` установлена):*

```text
┌────────────────────────────────────┐
│ Диагностика путей конфигурации     │
├──────────────────┬─────────────────┤
│ Параметр         │ Значение        │
├──────────────────┼─────────────────┤
│ Корень проекта   │ D:\PROJECTS\…   │
│ Основной конфиг  │ D:\PROJECTS\…   │
│ Конфиг окружения │ Не найден       │
│ Локальный конфиг │ Не найден       │
└──────────────────┴─────────────────┘

Список маркеров для поиска (в порядке приоритета):
 • config.yml
 • config.yaml
 • config.ini
 • config.json
 • config.local.yml
 • config.local.yaml
 • config.local.ini
 • config.local.json
 • pyproject.toml
 • .git
```

### 2. Вывод в формате JSON

```bash
chutils show-paths --json
```

*Вывод в консоли:*

```json
{
  "base_dir": "D:\\PROJECTS\\chutils",
  "main_config": "D:\\PROJECTS\\chutils\\config.yml",
  "env_config": null,
  "local_config": null,
  "search_markers": [
    "config.yml",
    "config.yaml",
    "config.ini",
    "config.json",
    "config.local.yml",
    "config.local.yaml",
    "config.local.ini",
    "config.local.json",
    "pyproject.toml",
    ".git"
  ]
}
```

---

## Как chutils определяет пути?

1. **Автоопределение корня:** Утилита поднимается вверх от текущей рабочей директории и ищет файлы-маркеры из
   `CONFIG_MARKERS`: `config.yml`, `config.yaml`, `config.ini`, `config.json`, `config.local.yml`, `config.local.yaml`,
   `config.local.ini`, `config.local.json`, `pyproject.toml`, `.git`. Если корень не найден по ним, используется
   `FALLBACK_MARKERS`: `antigravity.md`, `gemini.md`, `GEMINI.md`, `agents.md`, `AGENTS.md`, `.cursorrules`,
   `.windsurfrules`.
2. **Поиск файлов:** В корневом каталоге проверяется наличие основного конфигурационного файла (`config.yml`,
   `config.yaml`, `config.ini`, `config.json`, а также `config.local.*`).
3. **Локальные переопределения и окружения:** Рядом с выбранным основным файлом автоматически ищутся
   `<stem>.<CH_ENV><ext>` (окружение из переменной `CH_ENV`, по умолчанию `development`) и `<stem>.local<ext>`,
   которые сливаются с базовым (применяя настройки поверх). Имена строятся от основы выбранного основного файла:
   для `config.yml` это `config.development.yml` и `config.local.yml`, а если основным выбран `config.local.yml` —
   `config.local.development.yml` и `config.local.local.yml`.

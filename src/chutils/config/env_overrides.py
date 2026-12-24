"""
Переопределение конфигурации переменными окружения и Pydantic-алиасы.

Модуль отвечает за:
- обогащение словаря конфигурации значениями из переменных окружения
  с учётом имён полей Pydantic и их алиасов;
- сбор и применение переопределений `CH_SECTION_KEY` / `CH_SECTION__KEY`;
- поддержку отключения переопределений через `CH_DISABLE_ENV_OVERRIDE`.
"""

from __future__ import annotations

import json
import os
from typing import Any, get_args, get_origin

from chutils.typing import JSONDict

from . import utils


def is_env_override_disabled() -> bool:
    """Проверяет, отключено ли переопределение конфигурации окружением.

    Returns:
        True, если переменная CH_DISABLE_ENV_OVERRIDE задана как true/1/yes/y.
    """
    # chutils: ignore[ChutilsIntegrationRule]
    return os.getenv("CH_DISABLE_ENV_OVERRIDE", "").lower() in (
        "true",
        "1",
        "yes",
        "y",
    )


def enrich_config_data_with_pydantic_aliases(
    config_data: JSONDict, model: type[Any], section_prefix: str = ""
) -> None:
    """
    Обогащает словарь конфигурации значениями из переменных окружения
    с учетом имени полей и их алиасов (включая Pydantic AliasChoices).

    Args:
        config_data: Загруженный словарь конфигурации для обогащения.
        model: Pydantic модель.
        section_prefix: Префикс текущей секции для поиска переменных окружения.
    """
    disable_env_override = is_env_override_disabled()

    fields = getattr(model, "model_fields", None)
    if fields is None:
        fields = getattr(model, "__fields__", {})

    for field_name, field_info in fields.items():
        annotation = getattr(field_info, "annotation", None)
        if annotation is None:
            annotation = getattr(field_info, "type_", None)

        origin = get_origin(annotation)
        if origin is not None:
            args = [a for a in get_args(annotation) if a is not type(None)]
            if args:
                annotation = args[0]

        if isinstance(annotation, type) and (
            hasattr(annotation, "model_fields") or hasattr(annotation, "__fields__")
        ):
            created_empty = False
            sec_dict = config_data.get(field_name)
            if not isinstance(sec_dict, dict):
                for k, v in config_data.items():
                    if k.lower() == field_name.lower() and isinstance(v, dict):
                        sec_dict = v
                        break
                else:
                    sec_dict = {}
                    created_empty = True
                    config_data[field_name] = sec_dict

            new_prefix = (
                f"{section_prefix}_{field_name}" if section_prefix else field_name
            )
            enrich_config_data_with_pydantic_aliases(
                sec_dict, annotation, section_prefix=new_prefix
            )
            if created_empty and not sec_dict:
                config_data.pop(field_name, None)
            continue

        aliases: list[str] = [field_name]

        val_alias = getattr(field_info, "validation_alias", None)
        if val_alias is None:
            val_alias = getattr(field_info, "alias", None)

        if isinstance(val_alias, str):
            if val_alias not in aliases:
                aliases.append(val_alias)
        elif hasattr(val_alias, "choices"):
            choices = getattr(val_alias, "choices", [])
            for choice in choices:
                if isinstance(choice, str) and choice not in aliases:
                    aliases.append(choice)

        found_key = None
        for alias in aliases:
            if alias in config_data:
                found_key = alias
                break
            for k in config_data:
                if k.lower() == alias.lower():
                    found_key = k
                    break
            if found_key:
                break

        if not disable_env_override:
            for alias in aliases:
                key_up = alias.upper()
                candidates: list[str] = []
                if section_prefix:
                    sec_up = section_prefix.upper()
                    candidates.append(f"CH_{sec_up}__{key_up}")
                    candidates.append(f"CH_{sec_up}_{key_up}")
                candidates.extend([f"CH_{key_up}", key_up])

                env_val = None
                for cand in candidates:
                    # chutils: ignore[ChutilsIntegrationRule]
                    if cand in os.environ and os.environ[cand] != "":
                        # chutils: ignore[ChutilsIntegrationRule]
                        env_val = os.environ[cand]
                        break

                if env_val is not None:
                    if isinstance(env_val, str) and env_val.strip().startswith(
                        ("[", "{")
                    ):
                        try:
                            env_val = json.loads(env_val)
                        except Exception:
                            pass

                    for a in aliases:
                        config_data[a] = env_val
                    break


def collect_env_overrides(
    config_data: JSONDict, model: type[Any] | None
) -> JSONDict:
    """Собирает переопределения из переменных окружения.

    Args:
        config_data: Уже загруженный словарь конфигурации.
        model: Опциональная Pydantic-модель для сопоставления секций и ключей.

    Returns:
        Словарь переопределений, готовый для deep_merge с конфигурацией.
    """
    model_sec_map, model_keys_map = utils.extract_model_sections_and_keys(model)
    known_sections_map: dict[str, str] = dict(model_sec_map)
    known_keys_map: dict[str, dict[str, str]] = {
        k: dict(v) for k, v in model_keys_map.items()
    }

    # Секции из уже загруженных данных конфигурации имеют приоритет регистра
    for existing_sec, sec_val in config_data.items():
        known_sections_map[existing_sec.lower()] = existing_sec
        if isinstance(sec_val, dict):
            if existing_sec.lower() not in known_keys_map:
                known_keys_map[existing_sec.lower()] = {}
            for existing_key in sec_val:
                known_keys_map[existing_sec.lower()][
                    existing_key.lower()
                ] = existing_key

    env_overrides: JSONDict = {}
    # chutils: ignore[ChutilsIntegrationRule]
    for env_key, env_value in os.environ.items():
        if env_key.startswith("CH_") and env_key not in (
            "CH_ENV",
            "CH_DISABLE_ENV_OVERRIDE",
            "CH_DISABLE_KEYRING_WARNING",
        ):
            full_content = env_key[3:]
            if not full_content:
                continue

            val_to_store: Any = env_value
            if isinstance(env_value, str) and env_value.strip().startswith(("[", "{")):
                try:
                    val_to_store = json.loads(env_value)
                except Exception:
                    pass

            # 1. Первоочередная проверка на двойное подчёркивание __ (Pydantic / 12-Factor)
            if "__" in full_content:
                parts = [
                    p.strip("_") for p in full_content.split("__") if p.strip("_")
                ]
                if len(parts) >= 2:
                    sec_cand = parts[0]
                    actual_sec = known_sections_map.get(
                        sec_cand.lower(), sec_cand.lower()
                    )
                    if len(parts) == 2:
                        key_cand = parts[1]
                        sec_keys = known_keys_map.get(actual_sec.lower(), {})
                        actual_key = sec_keys.get(key_cand.lower(), key_cand.lower())
                        if actual_sec not in env_overrides:
                            env_overrides[actual_sec] = {}
                        env_overrides[actual_sec][actual_key] = val_to_store
                    else:
                        # Многоуровневая вложенность (len(parts) > 2)
                        curr = env_overrides
                        for i, part in enumerate(parts[:-1]):
                            node_name = (
                                known_sections_map.get(part.lower(), part.lower())
                                if i == 0
                                else part.lower()
                            )
                            curr = curr.setdefault(node_name, {})
                        curr[parts[-1].lower()] = val_to_store
                    continue

            # 2. Обратная совместимость: перебор одиночных '_' с учетом known_sections_map
            indices = [i for i, char in enumerate(full_content) if char == "_"]

            best_match = None
            # Проверяем варианты от самого длинного имени секции к самому короткому
            for idx in reversed(indices):
                s_candidate = full_content[:idx]
                k_candidate = full_content[idx + 1 :]
                if not s_candidate or not k_candidate:
                    continue

                # Проверяем, есть ли такая секция в известных секциях
                if s_candidate.lower() in known_sections_map:
                    actual_sec = known_sections_map[s_candidate.lower()]
                    sec_keys = known_keys_map.get(s_candidate.lower(), {})
                    actual_key = sec_keys.get(k_candidate.lower(), k_candidate.lower())
                    best_match = (actual_sec, actual_key)
                    break

            if best_match:
                actual_sec, actual_key = best_match
            else:
                # Если совпадений с существующими секциями нет,
                # используем стандартный сплит по первому '_'
                parts = full_content.split("_", 1)
                if len(parts) == 2:
                    actual_sec, actual_key = (
                        parts[0].lower(),
                        parts[1].lower(),
                    )
                else:
                    continue

            if actual_sec not in env_overrides:
                env_overrides[actual_sec] = {}
            env_overrides[actual_sec][actual_key] = val_to_store

    # Специфический ключ для secrets
    # chutils: ignore[ChutilsIntegrationRule]
    secrets_env = os.getenv("CH_DISABLE_KEYRING_WARNING")
    if secrets_env is not None:
        if "secrets" not in env_overrides:
            env_overrides["secrets"] = {}
        env_overrides["secrets"]["disable_keyring"] = secrets_env

    return env_overrides


def apply_env_overrides(
    config_data: JSONDict, model: type[Any] | None
) -> None:
    """Применяет переопределения из переменных окружения к конфигурации.

    Args:
        config_data: Словарь конфигурации, изменяемый на месте.
        model: Опциональная Pydantic-модель для сопоставления секций и ключей.
    """
    if is_env_override_disabled():
        return
    env_overrides = collect_env_overrides(config_data, model)
    if env_overrides:
        utils.deep_merge(config_data, env_overrides)

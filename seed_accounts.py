"""Добавить отсутствующие готовые учётные записи в локальную базу."""
from server import HTTPException, seed_accounts


if __name__ == "__main__":
    try:
        created, skipped = seed_accounts()
        print(f"Создано: {created}. Уже существуют: {skipped}.")
        print("Логины и пароли: Аккаунты.txt.")
    except HTTPException as error:
        raise SystemExit(error.detail)

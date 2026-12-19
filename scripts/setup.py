import secrets

from data.generate import generate
from src.settings import ROOT


def main():
    env = ROOT / '.env'
    if not env.exists():
        content = (ROOT / '.env.example').read_text().replace('REVIEW_API_KEY=\n', f'REVIEW_API_KEY={secrets.token_urlsafe(32)}\n')
        env.write_text(content)
        env.chmod(0o600)
    generate()
    print('Setup complete. Review key is stored in .env; never commit it.')


if __name__ == '__main__':
    main()

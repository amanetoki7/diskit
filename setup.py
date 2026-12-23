import re

from setuptools import find_packages, setup

with open('README.md', encoding='utf-8') as f:
    long_description = f.read()

with open('./diskit/__init__.py', encoding='utf-8') as f:
    version = re.findall(r"__version__ = '(.+)'", f.read())[0]


setup(
    name='diskit',
    version=version,
    packages=find_packages(include=['diskit', 'diskit.*']),
    install_requires=[
        # `proxy=` on AsyncClient arrived in httpx 0.26, replacing `proxies=`.
        'httpx[socks]>=0.26',
        # The gateway. 11 is the oldest release whose connect() signature the
        # session handles (extra_headers); 13+ (additional_headers) works too.
        'websockets>=11',
    ],
    entry_points={
        'console_scripts': [
            'diskit=diskit.cli:main',
            'diskit-response-agent=diskit.agent.cli:main',
        ],
    },
    python_requires='>=3.10',
    description=(
        'Discord user-account API wrapper for Python - no bot token required '
        '(a sibling of twikit for Discord).'
    ),
    keywords='discord, discord-api, selfbot, user-account, scraper, diskit, twikit, async, python, gateway',
    long_description=long_description,
    long_description_content_type='text/markdown',
    license='MIT',
    url='https://github.com/amanetoki7/diskit',
    package_data={'diskit': ['py.typed'], 'diskit.agent': ['amanetoki.md']},
    classifiers=[
        'Programming Language :: Python :: 3.10',
        'Programming Language :: Python :: 3.11',
        'Programming Language :: Python :: 3.12',
        'Programming Language :: Python :: 3.13',
        'License :: OSI Approved :: MIT License',
        'Operating System :: OS Independent',
    ],
)

from setuptools import setup, find_packages

with open("requirements.txt") as f:
    install_requires = f.read().strip().split("\n")

from saas_core import __version__ as version

setup(
    name="saas_core",
    version=version,
    description="Multi-Tenant SaaS Core Platform for Frappe",
    author="Frappe SaaS Team",
    author_email="dev@example.com",
    packages=find_packages(),
    zip_safe=False,
    include_package_data=True,
    install_requires=install_requires
)

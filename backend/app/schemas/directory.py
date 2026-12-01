from app.schemas.base import CamelModel


class DirectoryUserOut(CamelModel):
    display_name: str | None = None
    mail: str | None = None
    user_principal_name: str | None = None
    job_title: str | None = None

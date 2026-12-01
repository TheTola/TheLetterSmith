"""Independent local persistence and verified online publication labels."""
from publishing.expiration import publication_status


def project_status_text(settings, *, unsaved):
    if settings.get("recipient_name") == "TEST":
        return "TEST · temporary"
    local = "Unsaved changes" if unsaved else "Saved on this computer"
    state = publication_status(settings)
    if state == "published" and settings.get("publication_verified") is True:
        online = "Published online"
    elif state == "expired":
        online = "Publication expired"
    elif settings.get("published_page_url"):
        online = "Link added · publication unverified"
    else:
        online = "Not published"
    return f"{local} · {online}"

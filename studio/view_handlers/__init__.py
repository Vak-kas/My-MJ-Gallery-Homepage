from .profile import (
    index,
    profile,
    profile_basic,
    profile_contact,
    profile_contact_update,
    profile_contact_delete,
    profile_contact_toggle_visibility,
    profile_contact_reorder,
    profile_link_reorder,
    profile_links,
    profile_link_update,
    profile_link_delete,
    profile_link_toggle_visibility,
    profile_link_toggle_primary,
)
from .jobs import (
    job_board,
    job_catalog_add,
    job_check_now,
    job_posting_hide,
    job_postings_seen,
    job_target_create,
    job_target_delete,
    job_target_review,
    job_target_status,
    job_target_update,
    job_todo_create,
    job_todo_delete,
    job_todo_toggle,
)
from .resume_doc import (resume_builder, resume_doc_create, resume_doc_delete, resume_doc_duplicate, resume_doc_reset, resume_doc_save, resume_doc_sync,
                         resume_docx, resume_editor, resume_photo, resume_profile_save)
from .resume import (
    profile_resume,
    resume_answer_create,
    resume_answer_delete,
    resume_answer_save,
    resume_file_delete,
    resume_file_download,
)
from .career import (
    career,
    education_create,
    education_update,
    education_delete,
    education_toggle_visibility,
    education_reorder,
    internship_create,
    internship_update,
    internship_delete,
    internship_toggle_visibility,
    internship_reorder,
    research_create,
    research_update,
    research_delete,
    research_toggle_visibility,
    research_reorder,
    leadership_create,
    leadership_update,
    leadership_delete,
    leadership_toggle_visibility,
    leadership_reorder,
    teaching_create,
    teaching_update,
    teaching_delete,
    teaching_toggle_visibility,
    teaching_reorder,
)
from .activity import (
    activity,
    activity_create,
    activity_update,
    activity_delete,
    activity_toggle_visibility,
    activity_reorder,
)
from .award import (
    award,
    award_create,
    award_update,
    award_delete,
    award_toggle_visibility,
    award_reorder,
)
from .publication import (
    publication,
    publication_create,
    publication_update,
    publication_delete,
    publication_toggle_visibility,
    publication_reorder,
)
from .certification import (
    certification,
    certification_create,
    certification_update,
    certification_delete,
    certification_toggle_visibility,
    certification_reorder,
)
from .project import (
    project,
    project_create,
    project_update,
    project_delete,
    project_toggle_visibility,
    project_reorder,
)
from .skill import (
    skill,
    skill_create,
    skill_update,
    skill_delete,
    skill_toggle_visibility,
)
from .posts import (
    posts,
    post_visibility_update,
    post_delete,
)
from .community import community
from .users import users, user_detail
from .security import security, security_ip
from .settings import site_settings_view
from .categories import categories, category_create, category_update, category_move, category_delete
from .series import series, series_create, series_update, series_move, series_delete, series_part_move, series_part_add, series_part_remove
from .analytics import analytics, analytics_live
from .server import server, server_logs
from .ai_usage import ai_usage
from .mail_log import mail_log  # noqa: E402

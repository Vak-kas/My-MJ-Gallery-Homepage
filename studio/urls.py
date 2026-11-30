from django.urls import path
from . import view_handlers as views

app_name = 'studio'

urlpatterns = [
    path('', views.index, name='index'),
    path('profile/', views.profile, name='profile'),
    path('profile/basic/', views.profile_basic, name='profile_basic'),

    path('career/', views.career, name='career'),

    path('activity/', views.activity, name='activity'),
    path('activity/create/', views.activity_create, name='activity_create'),
    path('activity/<int:id>/update/', views.activity_update, name='activity_update'),
    path('activity/<int:id>/delete/', views.activity_delete, name='activity_delete'),
    path('activity/<int:id>/toggle-visibility/', views.activity_toggle_visibility, name='activity_toggle_visibility'),
    path('activity/reorder/', views.activity_reorder, name='activity_reorder'),
    
    path('award/', views.award, name='award'),
    path('award/create/', views.award_create, name='award_create'),
    path('award/<int:id>/update/', views.award_update, name='award_update'),
    path('award/<int:id>/delete/', views.award_delete, name='award_delete'),
    path('award/<int:id>/toggle-visibility/', views.award_toggle_visibility, name='award_toggle_visibility'),
    path('award/reorder/', views.award_reorder, name='award_reorder'),

    path('publication/', views.publication, name='publication'),
    path('publication/create/', views.publication_create, name='publication_create'),
    path('publication/<int:id>/update/', views.publication_update, name='publication_update'),
    path('publication/<int:id>/delete/', views.publication_delete, name='publication_delete'),
    path('publication/<int:id>/toggle-visibility/', views.publication_toggle_visibility, name='publication_toggle_visibility'),
    path('publication/reorder/', views.publication_reorder, name='publication_reorder'),

    path('certification/', views.certification, name='certification'),
    path('certification/create/', views.certification_create, name='certification_create'),
    path('certification/<int:id>/update/', views.certification_update, name='certification_update'),
    path('certification/<int:id>/delete/', views.certification_delete, name='certification_delete'),
    path('certification/<int:id>/toggle-visibility/', views.certification_toggle_visibility, name='certification_toggle_visibility'),
    path('certification/reorder/', views.certification_reorder, name='certification_reorder'),

    path('project/', views.project, name='project'),
    path('project/create/', views.project_create, name='project_create'),
    path('project/<int:id>/update/', views.project_update, name='project_update'),
    path('project/<int:id>/delete/', views.project_delete, name='project_delete'),
    path('project/<int:id>/toggle-visibility/', views.project_toggle_visibility, name='project_toggle_visibility'),
    path('project/reorder/', views.project_reorder, name='project_reorder'),

    path('posts/', views.posts, name='posts'),
    path('community/', views.community, name='community'),
    path('users/', views.users, name='users'),
    path('users/<int:id>/', views.user_detail, name='user_detail'),
    path('security/', views.security, name='security'),
    path('mail/', views.mail_log, name='mail'),
    path('security/ip/<str:ip>/', views.security_ip, name='security_ip'),
    path('analytics/', views.analytics, name='analytics'),
    path('analytics/live/', views.analytics_live, name='analytics_live'),
    path('server/', views.server, name='server'),
    path('server/logs/', views.server_logs, name='server_logs'),
    path('ai/', views.ai_usage, name='ai'),
    path('settings/', views.site_settings_view, name='settings'),
    path('categories/', views.categories, name='categories'),
    path('categories/create/', views.category_create, name='category_create'),
    path('categories/<int:id>/update/', views.category_update, name='category_update'),
    path('categories/<int:id>/move/', views.category_move, name='category_move'),
    path('categories/<int:id>/delete/', views.category_delete, name='category_delete'),
    path('series/', views.series, name='series'),
    path('series/create/', views.series_create, name='series_create'),
    path('series/<int:id>/update/', views.series_update, name='series_update'),
    path('series/<int:id>/move/', views.series_move, name='series_move'),
    path('series/<int:id>/delete/', views.series_delete, name='series_delete'),
    path('series/<int:id>/parts/move/', views.series_part_move, name='series_part_move'),
    path('series/<int:id>/parts/add/', views.series_part_add, name='series_part_add'),
    path('series/<int:id>/parts/remove/', views.series_part_remove, name='series_part_remove'),
    path('posts/<int:id>/visibility/', views.post_visibility_update, name='post_visibility_update'),
    path('posts/<int:id>/delete/', views.post_delete, name='post_delete'),

    path('skill/', views.skill, name='skill'),
    path('skill/create/', views.skill_create, name='skill_create'),
    path('skill/<int:id>/update/', views.skill_update, name='skill_update'),
    path('skill/<int:id>/delete/', views.skill_delete, name='skill_delete'),
    path('skill/<int:id>/toggle-visibility/', views.skill_toggle_visibility, name='skill_toggle_visibility'),
    
    # Education
    path('career/education/create/', views.education_create, name='education_create'),
    path('career/education/<int:id>/update/', views.education_update, name='education_update'),
    path('career/education/<int:id>/delete/', views.education_delete, name='education_delete'),
    path('career/education/<int:id>/toggle-visibility/', views.education_toggle_visibility, name='education_toggle_visibility'),
    path('career/education/reorder/', views.education_reorder, name='education_reorder'),
    
    # Internship
    path('career/internship/create/', views.internship_create, name='internship_create'),
    path('career/internship/<int:id>/update/', views.internship_update, name='internship_update'),
    path('career/internship/<int:id>/delete/', views.internship_delete, name='internship_delete'),
    path('career/internship/<int:id>/toggle-visibility/', views.internship_toggle_visibility, name='internship_toggle_visibility'),
    path('career/internship/reorder/', views.internship_reorder, name='internship_reorder'),
    
    # Research
    path('career/research/create/', views.research_create, name='research_create'),
    path('career/research/<int:id>/update/', views.research_update, name='research_update'),
    path('career/research/<int:id>/delete/', views.research_delete, name='research_delete'),
    path('career/research/<int:id>/toggle-visibility/', views.research_toggle_visibility, name='research_toggle_visibility'),
    path('career/research/reorder/', views.research_reorder, name='research_reorder'),
    
    # Leadership
    path('career/leadership/create/', views.leadership_create, name='leadership_create'),
    path('career/leadership/<int:id>/update/', views.leadership_update, name='leadership_update'),
    path('career/leadership/<int:id>/delete/', views.leadership_delete, name='leadership_delete'),
    path('career/leadership/<int:id>/toggle-visibility/', views.leadership_toggle_visibility, name='leadership_toggle_visibility'),
    path('career/leadership/reorder/', views.leadership_reorder, name='leadership_reorder'),
    
    # Teaching
    path('career/teaching/create/', views.teaching_create, name='teaching_create'),
    path('career/teaching/<int:id>/update/', views.teaching_update, name='teaching_update'),
    path('career/teaching/<int:id>/delete/', views.teaching_delete, name='teaching_delete'),
    path('career/teaching/<int:id>/toggle-visibility/', views.teaching_toggle_visibility, name='teaching_toggle_visibility'),
    path('career/teaching/reorder/', views.teaching_reorder, name='teaching_reorder'),

    path('profile/contact/', views.profile_contact, name='profile_contact'),
    path('profile/contact/<int:contact_id>/update/', views.profile_contact_update, name='profile_contact_update'),
    path('profile/contact/<int:contact_id>/visibility/', views.profile_contact_toggle_visibility, name='profile_contact_toggle_visibility'),
    path('profile/contact/<int:contact_id>/delete/', views.profile_contact_delete, name='profile_contact_delete'),
    path('profile/contact/reorder/', views.profile_contact_reorder, name='profile_contact_reorder'),
    path('profile/links/reorder/', views.profile_link_reorder, name='profile_link_reorder'),

    path('profile/links/', views.profile_links, name='profile_links'),
    path('profile/links/<int:link_id>/update/', views.profile_link_update, name='profile_link_update'),
    path('profile/links/<int:link_id>/delete/', views.profile_link_delete, name='profile_link_delete'),
    path('profile/links/<int:link_id>/toggle-visibility/', views.profile_link_toggle_visibility, name='profile_link_toggle_visibility'),
    path('profile/links/<int:link_id>/toggle-primary/', views.profile_link_toggle_primary, name='profile_link_toggle_primary'),
    
    path('profile/resume/', views.profile_resume, name='profile_resume'),
    path('profile/resume/note/', views.resume_note_save, name='resume_note_save'),
    path('profile/resume/file/<int:file_id>/', views.resume_file_download, name='resume_file_download'),
    path('profile/resume/file/<int:file_id>/delete/', views.resume_file_delete, name='resume_file_delete'),
    path('profile/resume/roles/create/', views.role_create, name='role_create'),
    path('profile/resume/roles/suggest/', views.role_suggest, name='role_suggest'),
    path('profile/resume/roles/<int:role_id>/update/', views.role_update, name='role_update'),
    path('profile/resume/roles/<int:role_id>/delete/', views.role_delete, name='role_delete'),
    path('profile/resume/roles/<int:role_id>/todos/create/', views.role_todo_create, name='role_todo_create'),
    path('profile/resume/todos/<int:todo_id>/toggle/', views.role_todo_toggle, name='role_todo_toggle'),
    path('profile/resume/todos/<int:todo_id>/delete/', views.role_todo_delete, name='role_todo_delete'),
]
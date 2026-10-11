"""Separate provider identity from the wire API protocol."""
from alembic import op
import sqlalchemy as sa

revision = '20260929_32'
down_revision = '20260928_31'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        'ai_provider_settings',
        sa.Column(
            'api_protocol',
            sa.String(length=40),
            nullable=False,
            server_default='chat_completions',
        ),
    )
    op.execute(
        """
        UPDATE ai_provider_settings
        SET api_protocol = CASE
            WHEN lower(provider_name) = 'claude'
              OR lower(provider_name) LIKE 'claude-%'
              OR lower(provider_name) LIKE 'anthropic-%'
              OR lower(coalesce(base_url, '')) LIKE '%/v1/messages%'
              OR lower(coalesce(model, '')) LIKE '%claude%'
                THEN 'messages'
            WHEN lower(provider_name) = 'gemini'
              OR lower(provider_name) LIKE 'gemini-%'
              OR lower(coalesce(base_url, '')) LIKE '%generativelanguage.googleapis.com%'
              OR lower(coalesce(base_url, '')) LIKE '%/v1beta/models%'
              OR lower(coalesce(model, '')) LIKE '%gemini%'
                THEN 'gemini_generate_content'
            ELSE 'chat_completions'
        END
        """
    )


def downgrade():
    op.drop_column('ai_provider_settings', 'api_protocol')

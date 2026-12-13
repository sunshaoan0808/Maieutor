"""Server-selected sources of a chat artifact, independent of model arguments."""
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.chat import ChatConversation, ChatProject, ChatProjectMaterial
from app.models.material import Chapter, Material


@dataclass(frozen=True)
class ChatArtifactScope:
    material_ids: tuple[int, ...]
    chapter_id: int | None

    @property
    def material_id(self) -> int | None:
        # A synthesis of several sources must not be attributed to one chapter.
        return self.material_ids[0] if len(self.material_ids) == 1 else None

    async def verify(self, db: AsyncSession, conversation: ChatConversation) -> None:
        """Recheck the selection under the write lock after any model wait."""
        if not self.material_ids and not self.chapter_id:
            return
        query = select(Material.id).where(Material.user_id == conversation.user_id,
                                          Material.id.in_(self.material_ids))
        if conversation.project_id is not None:
            query = query.join(ChatProjectMaterial).join(ChatProject).where(
                ChatProject.id == conversation.project_id, ChatProject.user_id == conversation.user_id,
                ChatProject.is_archived.is_(False))
        if self.chapter_id is not None:
            query = query.join(Chapter, Chapter.material_id == Material.id).where(
                Chapter.id == self.chapter_id, Material.id == self.material_id)
        if not self.material_ids or set(await db.scalars(query)) != set(self.material_ids):
            raise ValueError('chat_artifact_source_changed')

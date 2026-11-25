"""LP4 full-material deterministic heading detection with source offsets."""
from __future__ import annotations
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.services.material_outline import (
    find_chapters, find_outline, sampled_outline_context,
    _structured_candidates, _pdf_page_starts,
)


class MaterialOutlineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.old_data = os.environ.get('MNEMOX_DATA_DIR')
        os.environ['MNEMOX_DATA_DIR'] = str(self.root)
        (self.root/'uploads').mkdir(exist_ok=True)

    def tearDown(self):
        if self.old_data is None: os.environ.pop('MNEMOX_DATA_DIR',None)
        else: os.environ['MNEMOX_DATA_DIR'] = self.old_data
        self.temp.cleanup()

    def material(self, content, kind='md', file_path=None):
        return SimpleNamespace(content=content,file_type=kind,file_path=file_path)

    def test_30_chapter_100k_markdown_and_source_offsets(self):
        content = '# This is the book\n\n'
        for index in range(1,31):
            content += '## Chapter '+str(index)+'\n' + 'study body '+str(index)+' ' + ('Z'*3500)+'\n'
        self.assertGreater(len(content),100000)
        result = find_outline(self.material(content))
        self.assertEqual(result.source,'headings')
        self.assertEqual(len(result.chapters),30)
        for i,section in enumerate(result.chapters, start=1):
            self.assertEqual(section.level,2)
            self.assertEqual(section.title,'Chapter '+str(i))
            self.assertEqual(content[section.start:section.end].splitlines()[0],
                             '## Chapter '+str(i))
            if i<30:self.assertEqual(section.end,result.chapters[i].start)
        self.assertEqual(result.chapters[-1].end,len(content))

    def test_code_fences_skip_headings_and_toc_duplicate_uses_later_occurrence(self):
        content = (
            'Chapter 1 Basics\nChapter 2 Reasoning\nChapter 3 Memory\n'
            + 'Introduction '*45 + '\n'
            + 'Chapter 1 Basics\nThe true chapter begins.\n'
            + 'Chapter 2 Reasoning\nReal content.\n'
            + 'Chapter 3 Memory\nReal content.'
        )
        result = find_outline(self.material(content, 'pdf'))
        self.assertEqual(len(result.chapters),3)
        self.assertGreater(result.chapters[0].start,400)
        markdown = ('# My Book\n\n'
                    + '```python\n## Fake 1\n## Fake 2\n## Fake 3\n```\n'
                    + '## Real 1\nbody\n## Real 2\nbody\n## Real 3\n')
        result = find_outline(self.material(markdown))
        self.assertEqual([c.title for c in result.chapters],['Real 1','Real 2','Real 3'])

    def test_markdown_chinese_chapters_and_no_structure(self):
        text = ('第一章 基础\n中文。\n第二章 工具\n中文。\n第三章 记忆\n中文。')
        sections = find_chapters(self.material(text, 'md'))
        self.assertEqual([c.title for c in sections],
                         ['第一章 基础', '第二章 工具', '第三章 记忆'])
        self.assertFalse(find_chapters(self.material('The text is long but has no identifiable outline.','txt')))
        self.assertEqual(find_outline(self.material(' ','pdf')).source,'none')

    def test_word_heading_styles_in_uploaded_docx(self):
        from docx import Document
        file = self.root/'uploads'/'heading.docx'
        doc = Document()
        doc.add_heading('Book Title',level=0)
        for i in range(1,4):
            doc.add_heading('Unit '+str(i),level=1)
            doc.add_paragraph('Lesson '+str(i)+' text.')
        doc.save(str(file))
        source = '\n'.join(p.text for p in doc.paragraphs if p.text.strip())
        result = find_outline(self.material(source,'docx',str(file)))
        self.assertEqual(result.source,'docx_styles')
        self.assertEqual([c.title for c in result.chapters],['Unit 1','Unit 2','Unit 3'])
        self.assertEqual(source[result.chapters[2].start:result.chapters[2].end],
                         'Unit 3\nLesson 3 text.')

    def test_pdf_outline_recognizes_last_page_bookmark(self):
        from pypdf import PdfWriter
        file = self.root/'uploads'/'bookmarked.pdf'
        writer=PdfWriter()
        for i in range(1,4):
            writer.add_blank_page(width=300,height=300)
            writer.add_outline_item('Part '+str(i),i-1)
        with file.open('wb') as fp: writer.write(fp)
        content = 'Part 1\nPage one.\n\nPart 2\nPage two.\n\nPart 3\nPage three.'
        result = find_outline(self.material(content,'pdf',str(file)))
        self.assertEqual(result.source,'pdf_outline')
        self.assertEqual([c.title for c in result.chapters],['Part 1','Part 2','Part 3'])
        self.assertEqual(content[result.chapters[-1].start:result.chapters[-1].end],
                         'Part 3\nPage three.')

    def test_pdf_page_fallback_uses_text_excerpt_not_fake_offset(self):
        content='Page A starts\nPart one\n\nPage B starts\nReal second part'
        offsets = _pdf_page_starts(['Page A starts\npart1','Page B starts\npart2'],content)
        self.assertEqual(offsets[0],0)
        self.assertEqual(offsets[1],content.index('Page B'))
        candidates = _structured_candidates([
            ('Part one',1,0),('Second bookmark differs from visible text',1,1)
        ], content, offsets)
        self.assertEqual(candidates[1].offset,content.index('Page B'))

    def test_ai_outline_sampling_includes_end_and_is_bounded(self):
        text = ('Contents\n' + '\n'.join('Section '+str(i)+' ........ '+str(i) for i in range(1,7))
                + '\n') + 'middlestudy'*12000 + 'TAIL-SENTINEL-END'
        sample=sampled_outline_context(text)
        self.assertLessEqual(len(sample),12000)
        self.assertIn('Contents', sample)
        self.assertIn('TAIL-SENTINEL-END',sample)

    def test_more_than_60_chapters_is_explicitly_truncated(self):
        long = '# Book\n' + '\n'.join('## Topic '+str(i)+'\ncontent' for i in range(1,81))
        result = find_outline(self.material(long))
        self.assertEqual(len(result.chapters),60)
        self.assertTrue(result.truncated)

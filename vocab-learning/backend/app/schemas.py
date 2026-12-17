from typing import Literal, Any
from pydantic import BaseModel, Field, ConfigDict, field_validator, model_validator
from urllib.parse import urlsplit
from .examples import normalize_pos
class Input(BaseModel):
    model_config=ConfigDict(str_strip_whitespace=True,extra='forbid')
class SetInput(Input):
    title:str=Field(min_length=1,max_length=255)
    description:str|None=Field(None,max_length=5000)
class ExampleSource(Input):
    word:str=Field(max_length=255)
    meaning_vi:str=Field(max_length=2000)
    part_of_speech:str=Field(max_length=50)
    sense_id:str=Field(max_length=50)
    definition:str=Field(max_length=5000)
    example:str=Field(max_length=2000)
    method:Literal['automatic','llm_selected','manual_selection']
    source_urls:list[str]=Field(default_factory=list,max_length=20)
    license:str=Field(max_length=255)
    @field_validator('source_urls')
    @classmethod
    def safe_sources(cls, urls):
        if any(urlsplit(u).scheme!='https' or urlsplit(u).netloc!='en.wiktionary.org' for u in urls):
            raise ValueError('Invalid dictionary source URL')
        return urls
class WordInput(Input):
    word:str=Field(min_length=1,max_length=255)
    meaning_vi:str=Field(min_length=1,max_length=2000)
    part_of_speech:str|None=Field(None,max_length=50)
    ipa:str|None=Field(None,max_length=255)
    example:str|None=Field(None,max_length=2000)
    example_source:ExampleSource|None=None
    note:str|None=Field(None,max_length=2000)
    accepted_answers:list[str]=Field(default_factory=list,max_length=20)
    @field_validator('part_of_speech')
    @classmethod
    def pos(cls, value): return normalize_pos(value)
    @model_validator(mode='after')
    def source_matches_content(self):
        s=self.example_source
        if s and (s.word.casefold()!=self.word.casefold() or s.meaning_vi!=self.meaning_vi
                  or normalize_pos(s.part_of_speech)!=self.part_of_speech or s.example!=self.example):
            self.example_source=None
        return self
    @field_validator('accepted_answers')
    @classmethod
    def alternatives(cls,v):
        if any(not x.strip() or len(x)>255 for x in v): raise ValueError('Invalid alternative answer')
        return [x.strip() for x in v]
class WordsInput(Input):
    items:list[WordInput]=Field(min_length=1,max_length=500)
class DraftWord(BaseModel):
    word:str|None=None
    meaning_vi:str|None=None
    part_of_speech:str|None=None
    ipa:str|None=None
    example:str|None=None
    note:str|None=None
    needs_review:bool=False
    review_reason:str|None=None
class ExtractionResult(BaseModel):
    vocabularies:list[DraftWord]=Field(max_length=300)
Direction=Literal['en_vi','vi_en']
Kind=Literal['multiple_choice_en_vi','multiple_choice_vi_en','written','true_false','matching','fill_blank']
class ProgressItem(Input):
    vocabulary_id:str
    status:Literal['known','unknown']
class ProgressInput(Input):
    direction:Direction
    items:list[ProgressItem]=Field(min_length=1,max_length=500)
class QuizConfig(Input):
    question_count:int=Field(10,ge=1,le=50)
    question_types:list[Kind]=Field(min_length=1,max_length=6)
    shuffle_questions:bool=True
class Submit(Input):
    answers:dict[str,Any]=Field(default_factory=dict,max_length=50)

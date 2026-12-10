import os
from langchain_anthropic import ChatAnthropic
from langchain_groq import ChatGroq
from langchain_openai import ChatOpenAI
from enum import Enum
from pydantic import BaseModel
from typing import Tuple


class ModelProvider(str, Enum):
    """Enum for supported LLM providers"""
    OPENAI = "OpenAI"
    GROQ = "Groq"
    ANTHROPIC = "Anthropic"
    GEMINI = "Gemini"


class LLMModel(BaseModel):
    """Represents an LLM model configuration"""
    display_name: str
    model_name: str
    provider: ModelProvider

    def to_choice_tuple(self) -> Tuple[str, str, str]:
        """Convert to format needed for questionary choices"""
        return (self.display_name, self.model_name, self.provider.value)
    
    def is_deepseek(self) -> bool:
        """Check if the model is a DeepSeek model"""
        return self.model_name.startswith("deepseek")


AVAILABLE_MODELS = [
    LLMModel(
        display_name="[anthropic] claude-haiku-5.5",
        model_name="claude-haiku-5-5",
        provider=ModelProvider.ANTHROPIC
    ),
    LLMModel(
        display_name="[anthropic] claude-sonnet-5.5",
        model_name="claude-sonnet-5-5",
        provider=ModelProvider.ANTHROPIC
    ),
    LLMModel(
        display_name="[anthropic] claude-opus-5.5",
        model_name="claude-opus-5-5",
        provider=ModelProvider.ANTHROPIC
    ),
    LLMModel(
        display_name="[groq] gpt-oss 120b",
        model_name="openai/gpt-oss-120b",
        provider=ModelProvider.GROQ
    ),
    LLMModel(
        display_name="[openai] gpt-6-sol",
        model_name="gpt-6-sol",
        provider=ModelProvider.OPENAI
    ),
    LLMModel(
        display_name="[openai] gpt-6-astra",
        model_name="gpt-6-astra",
        provider=ModelProvider.OPENAI
    ),
    LLMModel(
        display_name="[gemini] gemini-3.8-flash",
        model_name="gemini-3.8-flash",
        provider=ModelProvider.GEMINI
    ),
]

LLM_ORDER = [model.to_choice_tuple() for model in AVAILABLE_MODELS]

def get_model_info(model_name: str) -> LLMModel | None:
    """Get model information by model_name"""
    return next((model for model in AVAILABLE_MODELS if model.model_name == model_name), None)

def get_model(model_name: str, model_provider: ModelProvider) -> ChatOpenAI | ChatGroq | None:
    if model_provider == ModelProvider.GROQ:
        api_key = os.getenv("GROQ_API_KEY")
        if not api_key:
            print(f"API Key Error: Please make sure GROQ_API_KEY is set in your .env file.")
            raise ValueError("Groq API key not found.  Please make sure GROQ_API_KEY is set in your .env file.")
        return ChatGroq(model=model_name, api_key=api_key)
    elif model_provider == ModelProvider.OPENAI:
        api_key = os.getenv("OPENAI_API_KEY")
        if not api_key:
            print(f"API Key Error: Please make sure OPENAI_API_KEY is set in your .env file.")
            raise ValueError("OpenAI API key not found.  Please make sure OPENAI_API_KEY is set in your .env file.")
        return ChatOpenAI(model=model_name, api_key=api_key)
    elif model_provider == ModelProvider.ANTHROPIC:
        api_key = os.getenv("ANTHROPIC_API_KEY")
        if not api_key:
            print(f"API Key Error: Please make sure ANTHROPIC_API_KEY is set in your .env file.")
            raise ValueError("Anthropic API key not found.  Please make sure ANTHROPIC_API_KEY is set in your .env file.")
        return ChatAnthropic(model=model_name, api_key=api_key)
    elif model_provider == ModelProvider.GEMINI:
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            print(f"API Key Error: Please make sure GEMINI_API_KEY is set in your .env file.")
            raise ValueError("Gemini API key not found. Please make sure GEMINI_API_KEY is set in your .env file.")
        
        return ChatOpenAI(
            api_key=api_key,
            base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
            model=model_name
        )
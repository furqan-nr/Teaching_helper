import os
from typing import Optional, Tuple

from google import genai


# Default to current publicly available flash model for v1beta generateContent
_DEFAULT_MODEL_NAME = "models/gemini-1.5-flash-002"

# Global client instance (initialized when API key is set)
_client: Optional[genai.Client] = None


def init_gemini(api_key: str) -> Optional[str]:
    """
    Initialize the Gemini client with the provided API key.
    Returns an error message if initialization fails, otherwise None.
    """
    global _client
    try:
        if not api_key:
            return "Missing Gemini API key."
        _client = genai.Client(api_key=api_key)
        # Also set environment variable for backward compatibility checks
        os.environ["GOOGLE_API_KEY"] = api_key
        return None
    except Exception as exc:  # pragma: no cover - defensive
        return f"Failed to initialize Gemini client: {exc}"


def generate_with_gemini(
    prompt: str,
    system_instruction: Optional[str] = None,
    model_name: str = _DEFAULT_MODEL_NAME,
    max_output_tokens: int = 2048,
) -> Tuple[Optional[str], Optional[str]]:
    """
    Execute a Gemini generation call and return (text, error).
    Keeps all SDK-specific handling in one place.
    """
    global _client

    # The API expects model IDs prefixed with "models/"; accept both forms for robustness.
    normalized_model = model_name if model_name.startswith("models/") else f"models/{model_name}"
    
    if not _client:
        api_key = os.getenv("GOOGLE_API_KEY")
        if not api_key:
            return None, "Gemini API key is not set. Please configure it in the sidebar."
        try:
            _client = genai.Client(api_key=api_key)
        except Exception as exc:
            return None, f"Failed to initialize Gemini client: {exc}"

    try:
        # Build the request parameters for the new API
        # The new API uses: client.models.generate_content(model="...", contents="...", config={...})
        generation_config = {
            "max_output_tokens": max_output_tokens,
            "temperature": 0.35,
        }
        
        # Build the API call parameters
        api_params = {
            "model": normalized_model,
            "contents": prompt,
            "config": generation_config,
        }
        
        # Add system instruction only if provided (some APIs don't accept None)
        if system_instruction:
            api_params["system_instruction"] = system_instruction
        
        # Generate content using the new API
        response = _client.models.generate_content(**api_params)
        
        # Extract text from response
        # The new google.genai API typically returns response.text directly
        if not response:
            return None, "Empty response from Gemini."
        
        # Try multiple ways to extract the text (for robustness)
        generated_text = None
        
        # Method 1: Direct .text attribute (most common)
        if hasattr(response, 'text') and response.text:
            generated_text = response.text
        # Method 2: Access through candidates (fallback for some API versions)
        elif hasattr(response, 'candidates') and response.candidates:
            candidate = response.candidates[0]
            if hasattr(candidate, 'content'):
                content = candidate.content
                if hasattr(content, 'parts') and content.parts:
                    # Extract text from parts
                    text_parts = [part.text for part in content.parts if hasattr(part, 'text') and part.text]
                    if text_parts:
                        generated_text = "".join(text_parts)
                elif hasattr(content, 'text'):
                    generated_text = content.text
        
        if not generated_text:
            return None, "Empty response from Gemini."
        
        return generated_text, None
    except Exception as exc:  # pragma: no cover - defensive
        return None, f"Gemini call failed: {exc}"

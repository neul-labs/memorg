import pytest
import asyncio
from unittest.mock import Mock, AsyncMock
from memorg.window_optimizer import (
    SummarizedContent, OptimizedContext,
    ProgressiveSummarization, TokenOptimizer,
    ContextWindowOptimizer
)
from memorg.models import Entity, EntityType

class TestProgressiveSummarization:
    """Test the ProgressiveSummarization implementation."""
    
    @pytest.fixture
    def summarization_strategy(self, mock_openai_client):
        """Create a ProgressiveSummarization instance for testing."""
        return ProgressiveSummarization(mock_openai_client)
    
    def test_init(self, summarization_strategy, mock_openai_client):
        """Test initialization of ProgressiveSummarization."""
        assert summarization_strategy.openai_client == mock_openai_client
    
    def test_chunk_content(self, summarization_strategy):
        """Test chunking content into smaller pieces."""
        # Create a long content string
        content = "This is a test sentence. " * 1000  # Long content
        
        # Chunk the content
        chunks = summarization_strategy._chunk_content(content, max_chunk_tokens=100)
        
        # Should return a list of chunks
        assert isinstance(chunks, list)
        assert len(chunks) > 0

class TestTokenOptimizer:
    """Test the TokenOptimizer implementation."""
    
    @pytest.fixture
    def token_optimizer(self, mock_openai_client):
        """Create a TokenOptimizer instance for testing."""
        return TokenOptimizer(mock_openai_client, max_tokens=1000)
    
    def test_init(self, token_optimizer, mock_openai_client):
        """Test initialization of TokenOptimizer."""
        assert token_optimizer.openai_client == mock_openai_client
        assert token_optimizer.max_tokens == 1000
    
    @pytest.mark.asyncio
    async def test_optimize_within_limit(self, token_optimizer):
        """Test optimizing content that is already within token limits."""
        content = "Short content"
        
        # Optimize the content
        result = await token_optimizer.optimize(content, max_tokens=1000)
        
        # Should return the same content since it's within limits
        assert isinstance(result, OptimizedContext)
        assert result.content == content
    
    @pytest.mark.asyncio
    async def test_optimize_exceeds_limit(self, token_optimizer, mock_openai_client):
        """Test optimizing content that exceeds token limits."""
        # Mock OpenAI response
        mock_response = Mock()
        mock_response.choices = [Mock()]
        mock_response.choices[0].message.content = "Optimized content"
        mock_openai_client.chat.completions.create.return_value = mock_response
        
        # Create content that would exceed token limits
        content = "Very long content. " * 1000
        
        # Optimize the content
        result = await token_optimizer.optimize(content, max_tokens=100)
        
        # Should return optimized content
        assert isinstance(result, OptimizedContext)
        assert result.content == "Optimized content"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("reply", ["word " * 50, ""])
    async def test_optimize_output_fits_max_tokens(self, token_optimizer, mock_openai_client, reply):
        """An over-long or empty model reply still fits max_tokens."""
        mock_response = Mock()
        mock_response.choices = [Mock()]
        mock_response.choices[0].message.content = reply
        mock_openai_client.chat.completions.create.return_value = mock_response

        content = "Original content worth keeping. " * 50
        result = await token_optimizer.optimize(content, max_tokens=10)

        assert result.token_count <= 10
        assert result.content
        assert result.metadata["truncated"] is True

class TestContextWindowOptimizer:
    """Test the ContextWindowOptimizer implementation."""
    
    @pytest.fixture
    def context_optimizer(self, mock_openai_client):
        """Create a ContextWindowOptimizer instance for testing."""
        summarization_strategy = ProgressiveSummarization(mock_openai_client)
        token_optimizer = TokenOptimizer(mock_openai_client)
        return ContextWindowOptimizer(
            summarization_strategy=summarization_strategy,
            token_optimization_strategy=token_optimizer
        )
    
    def test_init(self, context_optimizer):
        """Test initialization of ContextWindowOptimizer."""
        assert context_optimizer.summarization_strategy is not None
        assert context_optimizer.token_optimization_strategy is not None
    
    @pytest.mark.asyncio
    @pytest.mark.parametrize("spare_tokens", [0, 100])
    async def test_context_within_budget_skips_summary(
        self, context_optimizer, mock_openai_client, spare_tokens
    ):
        response = Mock()
        response.choices = [Mock()]
        response.choices[0].message.content = "Summary"
        mock_openai_client.chat.completions.create.return_value = response
        content = "Keep this text exactly as written.\n"
        entities = [Entity("test", EntityType.PERSON, 0.8, {})]
        encoding = context_optimizer.token_optimization_strategy.encoding
        count = len(encoding.encode(content))

        result = await context_optimizer.optimize_context(content, entities, count + spare_tokens)

        mock_openai_client.chat.completions.create.assert_not_called()
        assert result.content == content
        assert result.token_count == count
        assert result.preserved_entities == entities
        assert result.metadata == {"optimization_level": 1.0, "summarized": False}

    @pytest.mark.asyncio
    async def test_context_over_budget_still_summarizes(self, context_optimizer, mock_openai_client):
        response = Mock()
        response.choices = [Mock()]
        response.choices[0].message.content = "Short summary"
        mock_openai_client.chat.completions.create.return_value = response

        result = await context_optimizer.optimize_context("Long content " * 50, [], max_tokens=10)

        mock_openai_client.chat.completions.create.assert_awaited_once()
        assert result.content == "Short summary"

    def test_create_prompt_template(self, context_optimizer):
        """Test creating a prompt template."""
        # Create a test context
        context = OptimizedContext(
            content="Test context content",
            token_count=100,
            preserved_entities=[Entity("test", EntityType.PERSON, 0.8, {})],
            metadata={}
        )
        
        # Create a prompt template
        template = context_optimizer.create_prompt_template(context, template_type="default")
        
        # Should return a string
        assert isinstance(template, str)
        assert "Test context content" in template
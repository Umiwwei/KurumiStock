#!/usr/bin/env python3
"""Test cases for deepseek_review.py"""

import os
import sys
import unittest
from unittest.mock import patch, MagicMock

# Add the scripts directory to the path so we can import deepseek_review
sys.path.insert(0, os.path.join(os.path.dirname(__file__)))

import deepseek_review


class TestProvidersFunction(unittest.TestCase):
    """Test the providers function with different environment configurations."""

    def test_no_keys_configured(self):
        """Test when neither API key is configured."""
        env = {}
        result = deepseek_review.providers(env)
        self.assertEqual(result, [])

    def test_only_opencode_key_configured(self):
        """Test when only OPENCODE_API_KEY is configured."""
        env = {"OPENCODE_API_KEY": "test_opencode_key"}
        result = deepseek_review.providers(env)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["name"], "OpenCode Go")
        self.assertEqual(result[0]["key"], "test_opencode_key")

    def test_only_deepseek_key_configured(self):
        """Test when only DEEPSEEK_API_KEY is configured."""
        env = {"DEEPSEEK_API_KEY": "test_deepseek_key"}
        result = deepseek_review.providers(env)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["name"], "DeepSeek")
        self.assertEqual(result[0]["key"], "test_deepseek_key")

    def test_both_keys_configured(self):
        """Test when both API keys are configured."""
        env = {
            "OPENCODE_API_KEY": "test_opencode_key",
            "DEEPSEEK_API_KEY": "test_deepseek_key"
        }
        result = deepseek_review.providers(env)
        self.assertEqual(len(result), 2)
        # Should prioritize OpenCode Go first
        self.assertEqual(result[0]["name"], "OpenCode Go")
        self.assertEqual(result[1]["name"], "DeepSeek")


class TestReadStreamFunction(unittest.TestCase):
    """Test the read_stream function with various inputs."""

    def test_empty_stream_with_finish_reason(self):
        """Test read_stream with finish reason in stream."""
        lines = [
            b'data: {"choices": [{"finish_reason": "stop", "delta": {"content": ""}}]}\n',
            b'data: [DONE]\n'
        ]
        result = deepseek_review.read_stream(lines)
        self.assertIn("choices", result)
        self.assertEqual(result["choices"][0]["message"]["content"], "")
        self.assertEqual(result["choices"][0]["finish_reason"], "stop")

    def test_valid_sse_stream(self):
        """Test read_stream with valid SSE formatted data."""
        lines = [
            b'data: {"choices": [{"delta": {"content": "Hello"}}]}\n',
            b'data: {"choices": [{"delta": {"content": " World"}, "finish_reason": "stop"}]}\n',
            b'data: [DONE]\n'
        ]
        result = deepseek_review.read_stream(lines)
        self.assertEqual(result["choices"][0]["message"]["content"], "Hello World")
        self.assertEqual(result["choices"][0]["finish_reason"], "stop")

    def test_stream_with_error(self):
        """Test read_stream when stream contains error."""
        lines = [
            b'data: {"error": {"message": "Test error"}}\n'
        ]
        with self.assertRaises(deepseek_review.Failover) as cm:
            deepseek_review.read_stream(lines)
        self.assertIn("流里返回了错误", str(cm.exception))


class TestCallFunction(unittest.TestCase):
    """Test the call function behavior."""

    @patch('urllib.request.urlopen')
    def test_call_success(self, mock_urlopen):
        """Test successful API call."""
        # Mock response with proper iterable interface
        class MockResponse:
            def __iter__(self):
                yield b'data: {"choices": [{"delta": {"content": "test"}, "finish_reason": "stop"}]}\n'
                yield b'data: [DONE]\n'
                
            def __enter__(self):
                return self
                
            def __exit__(self, *args):
                pass
                
        mock_response = MockResponse()
        mock_urlopen.return_value = mock_response
        
        provider = {
            "name": "TestProvider",
            "url": "http://test.url",
            "model": "test-model",
            "key": "test-key",
            "headers": {}
        }
        messages = [{"role": "user", "content": "test"}]
        
        result = deepseek_review.call(provider, messages)
        self.assertEqual(result["choices"][0]["message"]["content"], "test")
        self.assertEqual(result["choices"][0]["finish_reason"], "stop")

    @patch('urllib.request.urlopen')
    def test_call_http_error_failover(self, mock_urlopen):
        """Test HTTP errors that should trigger failover."""
        from urllib.error import HTTPError
        # Create a proper mock response object with decode method
        mock_fp = MagicMock()
        mock_fp.decode = MagicMock(return_value='{"error": {"message": "Test error"}}')
        mock_urlopen.side_effect = HTTPError(
            url='http://test.url',
            code=500,
            msg='Internal Server Error',
            hdrs={},
            fp=mock_fp
        )
        
        provider = {
            "name": "TestProvider",
            "url": "http://test.url",
            "model": "test-model",
            "key": "test-key",
            "headers": {}
        }
        messages = [{"role": "user", "content": "test"}]
        
        with self.assertRaises(deepseek_review.Failover):
            deepseek_review.call(provider, messages)


if __name__ == '__main__':
    unittest.main()
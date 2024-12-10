// src/utils/openai.ts
import axios from 'axios'

// 定义消息类型
export interface ChatMessage {
    role: 'system' | 'user' | 'assistant'
    content: string
}

// 定义 OpenAI 响应接口
interface OpenAIResponse {
    id: string
    object: string
    created: number
    model: string
    choices: Array<{
        index: number
        message: {
            role: string
            content: string
        }
        finish_reason: string
    }>
    usage: {
        prompt_tokens: number
        completion_tokens: number
        total_tokens: number
    }
}

// OpenAI 聊天函数
export async function chat(
    messages: ChatMessage[],
    apiKey: string,
    options: {
        model?: string
        temperature?: number
        max_tokens?: number
        onEnd?: () => void
    } = {}
): Promise<string> {
    const defaultOptions = {
        model: 'gpt-4o-2024-08-06',
        temperature: 0.7,
        max_tokens: 1000
    }

    const config = { ...defaultOptions, ...options }

    try {
        const response = await axios.post<OpenAIResponse>(
            'https://chatapi.nloli.xyz/v1/chat/completions',
            {
                model: config.model,
                messages: messages,
                temperature: config.temperature,
                max_tokens: config.max_tokens
            },
            {
                headers: {
                    'Content-Type': 'application/json',
                    'Authorization': `Bearer ${apiKey}`
                }
            }
        )

        // 返回第一个选择的消息内容
        return response.data.choices[0].message.content.trim()
    } catch (error) {
        // 统一错误处理
        if (axios.isAxiosError(error)) {
            // 处理 Axios 特定错误
            const errorMsg = error.response?.data?.error?.message || '未知错误'
            throw new Error(`OpenAI API 调用失败: ${errorMsg}`)
        } else {
            // 处理其他类型错误
            throw new Error(`OpenAI API 调用发生未知错误: ${error}`)
        }
    }
}

// 流式响应处理函数
export async function chatStream(
    messages: ChatMessage[],
    apiKey: string,
    onMessage: (chunk: string) => void,
    options: {
        model?: string
        temperature?: number
        max_tokens?: number
    } = {}
): Promise<void> {
    const defaultOptions = {
        model: 'gpt-4o-2024-08-06',
        temperature: 0.7,
        max_tokens: 1000
    }

    const config = { ...defaultOptions, ...options }

    try {
        const response = await fetch('https://chatapi.nloli.xyz/v1/chat/completions', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${apiKey}`
            },
            body: JSON.stringify({
                model: config.model,
                messages: messages,
                temperature: config.temperature,
                max_tokens: config.max_tokens,
                stream: true  // 开启流式响应
            })
        })

        // 响应状态码检查
        if (!response.ok) {
            throw new Error(`HTTP错误! 状态: ${response.status}`);
        }

        // 获取读取器
        const reader = response.body?.getReader();
        if (!reader) {
            throw new Error('无法创建响应读取器');
        }

        const decoder = new TextDecoder();

        while (true) {
            try {
                const { done, value } = await reader.read();

                // 如果读取完毕，跳出循环
                if (done) {
                    break;
                }

                // 确保 value 存在
                if (value) {
                    // 解码数据
                    const chunk = decoder.decode(value, { stream: true });

                    // 解析数据流中的 JSON 片段
                    const lines = chunk.split('\n');
                    for (const line of lines) {
                        if (line.startsWith('data: ')) {
                            const data = line.slice(6).trim();

                            // 跳过结束标记
                            if (data === '[DONE]') break;

                            try {
                                const parsed = JSON.parse(data);
                                const delta = parsed.choices[0]?.delta?.content;

                                if (delta) {
                                    onMessage(delta);
                                }
                            } catch (parseError) {
                                console.error('解析错误:', parseError);
                            }
                        }
                    }
                }
            } catch (error) {
                console.error('Stream 处理错误:', error);
                throw error;
            }
        }
    } catch (error) {
        console.error('Stream 调用错误:', error);
        throw error;
    }
}

// 创建上下文管理器
export class ChatContext {
    private messages: ChatMessage[] = []

    // 添加系统消息
    addSystemMessage(content: string) {
        this.messages.push({ role: 'system', content })
    }

    // 添加用户消息
    addUserMessage(content: string) {
        this.messages.push({ role: 'user', content })
    }

    // 获取当前上下文
    getMessages(): ChatMessage[] {
        return this.messages
    }

    // 清空上下文
    clear() {
        this.messages = []
    }
}

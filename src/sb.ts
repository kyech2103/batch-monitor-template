// 화면마다 Supabase 연결 하나
import { createClient } from './supabase';

export const sb = createClient();

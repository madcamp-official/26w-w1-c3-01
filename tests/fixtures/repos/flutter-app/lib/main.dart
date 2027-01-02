import 'package:flutter/material.dart';

void main() => runApp(const HabitApp());

class HabitApp extends StatelessWidget {
  const HabitApp({super.key});
  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: '습관 기록',
      routes: {
        '/': (context) => const HomeScreen(),
        '/stats': (context) => const StatsScreen(),
      },
    );
  }
}

class HomeScreen extends StatelessWidget {
  const HomeScreen({super.key});
  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('오늘의 습관')),
      body: Center(child: Column(mainAxisSize: MainAxisSize.min, children: [
        const Text('물 2리터 마시기'),
        ElevatedButton(onPressed: () => Navigator.pushNamed(context, '/stats'), child: const Text('통계 보기')),
      ])),
    );
  }
}

class StatsScreen extends StatelessWidget {
  const StatsScreen({super.key});
  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('통계')),
      body: const Center(child: Text('이번 주 달성률 80%')),
    );
  }
}

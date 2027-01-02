package org.camp.feed

class HomeActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent { FeedApp() }
    }
}

@Composable
fun FeedApp() {
    val nav = rememberNavController()
    NavHost(nav, startDestination = "feed") {
        composable("feed") { FeedScreen(onOpen = { nav.navigate("detail") }, onSettings = { nav.navigate("settings") }) }
        composable("detail") { DetailScreen() }
        composable("settings") { SettingsScreen() }
    }
}

@Composable
fun FeedScreen(onOpen: () -> Unit, onSettings: () -> Unit) {
    LaunchedEffect(Unit) { FeedRepository.posts() }
    LazyColumn { item { Text("오늘의 캠프 소식") } }
    Button(onClick = onOpen) { Text("소식 자세히") }
    Button(onClick = onSettings) { Text("설정 열기") }
}

@Composable
fun DetailScreen() { Text("소식 상세") }

@Composable
fun SettingsScreen() { Switch(checked = true, onCheckedChange = {}); Text("알림 설정") }

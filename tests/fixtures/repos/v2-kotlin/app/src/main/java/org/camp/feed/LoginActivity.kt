package org.camp.feed

class LoginActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent {
            Column {
                Text("캠프 피드 로그인")
                OutlinedTextField(value = "", onValueChange = {}, label = { Text("이메일") })
                Button(onClick = { startActivity(Intent(this@LoginActivity, HomeActivity::class.java)) }) { Text("로그인") }
            }
        }
    }
}

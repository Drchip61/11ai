import time
import requests

url = "http://127.0.0.1:5054"


# 测试载入数据集
def test_load_dataset(dataset_name):
    response = requests.post(
        f"{url}/load_dataset", json={"dataset": dataset_name, "type": "BGE"}
    )
    print("Load Dataset Response:", response.status_code, response.json())


# 测试查询
def test_query(dataset_name, query_text):
    response = requests.post(
        f"{url}/query",
        json={
            "dataset": dataset_name,
            "query": query_text,
            "k": 100,
            "score_threshold": 0.7,
        },
    )
    print("Query Response:", response.status_code, response.json())


if __name__ == "__main__":
    dataset_name = "amiya_motion"
    query_text = "站立不动"

    # 测试加载数据集
    test_load_dataset(dataset_name)

    # 测试查询
    start = time.time()
    test_query(dataset_name, query_text)
    print("Query time:", time.time() - start, "seconds")
